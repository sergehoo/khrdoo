# -*- coding: utf-8 -*-
"""Alerte de rupture : du tableau de bord vers une action concrète.

Une carte qu'il faut aller regarder n'est pas une alerte. Ce module crée, sur
la fiche de l'employé concerné, une **activité à faire** assignée à son
responsable (à défaut au responsable RH de la société), pour chaque contrat
arrivant à échéance dans le délai configuré.

Choix volontaires :

* **Activité et non e-mail.** Une activité fonctionne sans serveur SMTP, reste
  visible dans Odoo, se referme quand le travail est fait, et ne se perd pas
  dans une boîte de réception. Odoo enverra de lui-même le rappel par courriel
  dès qu'un serveur sortant sera opérationnel.
* **Idempotent.** La tâche s'exécute tous les jours : elle vérifie l'absence
  d'activité ouverte portant la même référence de contrat avant d'en créer une.
  Aucun doublon, même après plusieurs passages ou un redémarrage.
* **Le code vit sur ``hr.employee``**, pas sur ``hr.contract`` : ce dernier
  disparaît en Odoo 19 et un ``_inherit`` sur un modèle absent empêcherait le
  module entier de se charger.
"""
import logging

from dateutil.relativedelta import relativedelta

from odoo import api, fields, models

_logger = logging.getLogger(__name__)

# Repère inséré dans le résumé de l'activité pour la retrouver sans champ
# supplémentaire sur mail.activity.
MARQUEUR = "[Échéance contrat #%s]"


class HrEmployee(models.Model):
    _inherit = "hr.employee"

    @api.model
    def _kd_param_jours(self):
        """Délai d'alerte, en jours, réglable sans toucher au code.

        Paramètre système ``kaydan_hr_dashboard.alert_days`` (30 par défaut).
        """
        valeur = self.env["ir.config_parameter"].sudo().get_param(
            "kaydan_hr_dashboard.alert_days", "30")
        try:
            return max(int(valeur), 1)
        except (TypeError, ValueError):
            return 30

    @api.model
    def _kd_responsable(self, contrat):
        """Qui doit traiter l'échéance : le responsable hiérarchique, sinon le
        responsable RH de l'employé, sinon l'auteur de la tâche planifiée."""
        employe = contrat.employee_id
        for candidat in (employe.parent_id.user_id,
                         employe.leave_manager_id if "leave_manager_id" in employe._fields
                         else self.env["res.users"]):
            if candidat:
                return candidat
        return self.env.ref("base.user_admin", raise_if_not_found=False) or self.env.user

    @api.model
    def _kd_cron_contract_alerts(self):
        """Tâche quotidienne : une activité par contrat proche de son terme."""
        if "hr.contract" not in self.env:
            _logger.info("Alerte échéances : modèle hr.contract absent, rien à faire.")
            return

        jours = self._kd_param_jours()
        today = fields.Date.context_today(self)
        limite = today + relativedelta(days=jours)

        Contract = self.env["hr.contract"].sudo()
        contrats = Contract.search([
            ("state", "=", "open"),
            ("date_end", "!=", False),
            ("date_end", "<=", limite),
        ], order="date_end asc")
        if not contrats:
            return

        Activity = self.env["mail.activity"].sudo()
        modele_employe = self.env["ir.model"]._get_id("hr.employee")
        type_todo = self.env.ref("mail.mail_activity_data_todo",
                                 raise_if_not_found=False)

        # Une seule requête pour connaître les activités déjà posées.
        existantes = set()
        for a in Activity.search_read(
                [("res_model_id", "=", modele_employe), ("summary", "like", "Échéance contrat #")],
                ["summary"], load=False):
            existantes.add(a["summary"])

        cree = 0
        for contrat in contrats:
            employe = contrat.employee_id
            if not employe:
                continue
            resume = MARQUEUR % contrat.id
            if resume in existantes:
                continue
            restant = (contrat.date_end - today).days
            if restant < 0:
                note = ("Le contrat de <b>%s</b> est arrivé à terme le %s, soit il y a "
                        "<b>%s jour(s)</b>, et figure toujours comme « En cours ». "
                        "Un contrat à durée déterminée laissé ouvert au-delà de son "
                        "terme expose à une requalification : régularisez-le "
                        "(renouvellement, clôture ou passage en durée indéterminée)."
                        ) % (employe.name, fields.Date.to_string(contrat.date_end), -restant)
            else:
                note = ("Le contrat de <b>%s</b> arrive à échéance le %s, dans "
                        "<b>%s jour(s)</b>. Décidez du renouvellement, de la clôture "
                        "ou du passage en durée indéterminée avant cette date."
                        ) % (employe.name, fields.Date.to_string(contrat.date_end), restant)
            Activity.create({
                "res_model_id": modele_employe,
                "res_id": employe.id,
                "activity_type_id": type_todo.id if type_todo else False,
                "summary": resume,
                "note": note,
                "date_deadline": max(contrat.date_end - relativedelta(days=7), today),
                "user_id": self._kd_responsable(contrat).id,
            })
            cree += 1

        _logger.info("Alerte échéances : %s contrat(s) dans les %s jours, "
                     "%s activité(s) créée(s).", len(contrats), jours, cree)
