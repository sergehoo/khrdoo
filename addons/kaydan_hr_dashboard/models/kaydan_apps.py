# -*- coding: utf-8 -*-
"""Vue « Groupe » : les autres applications, alimentées par les données réelles.

Pourquoi ce code plutôt qu'un tableau de bord tableur d'Odoo : lorsqu'un
tableau `spreadsheet.dashboard` ne trouve aucune donnée, Odoo sert à la place
un **échantillon de démonstration** (``_dashboard_is_empty()`` →
``sample_dashboard_file_path``), avec des montants inventés en dollars. Sur une
base neuve, l'utilisateur lit donc des chiffres qui ne sont pas les siens.

Ici, rien n'est inventé : chaque bloc interroge le modèle réel et, s'il est
vide, le dit en toutes lettres. Les sections se remplissent d'elles-mêmes à
mesure que les équipes saisissent devis, factures, tâches ou candidatures.

Règles tenues :

* une application absente de l'instance ne produit aucune section ;
* un refus de droits se distingue d'une absence de données — un assistant RH
  ne doit pas lire « aucune facture » alors qu'il n'a simplement pas accès à
  la comptabilité ;
* tous les montants sont formatés côté serveur dans la devise de la société
  (XOF ici), jamais en dollars ;
* aucune boucle Python ne requête par enregistrement.
"""
import logging

from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError
from odoo.tools.misc import formatLang

from .hr_employee import attach_pct

_logger = logging.getLogger(__name__)

MAX_BARRES = 8


class HrEmployee(models.Model):
    _inherit = "hr.employee"

    # ------------------------------------------------------------------
    #  Outils communs
    # ------------------------------------------------------------------
    def _kd_scope(self, company_ids):
        """Domaine de périmètre société, tolérant aux enregistrements sans société.

        `company_id` n'est PAS obligatoire sur project.project, project.task,
        crm.lead, account.move, hr.applicant ni hr.job. Dans la sémantique
        multi-sociétés d'Odoo, un enregistrement sans société appartient à
        toutes : filtrer sur `in company_ids` seul le fait disparaître. Mesuré
        sur une base de test, cela masquait 4 projets sur 4, 49 tâches sur 49
        et 13 pistes CRM sur 39. On reprend donc la forme utilisée par les
        règles d'enregistrement d'Odoo elles-mêmes.
        """
        return ["|", ("company_id", "=", False), ("company_id", "in", company_ids)]

    def _kd_montant(self, valeur):
        """Montant formaté dans la devise de la société courante."""
        return formatLang(self.env, valeur or 0.0,
                          currency_obj=self.env.company.currency_id)

    def _kd_somme(self, model, domaine, champ):
        """Somme d'un champ sur un domaine, en une seule requête."""
        groupes = self.env[model]._read_group(domaine, [], ["%s:sum" % champ])
        return (groupes[0][0] or 0.0) if groupes else 0.0

    def _kd_barres(self, model, domaine, groupby, agregat="__count", limite=MAX_BARRES):
        """Liste `{label, value}` triée, prête pour les barres horizontales."""
        lignes = []
        for valeur, mesure in self.env[model]._read_group(domaine, [groupby], [agregat]):
            if hasattr(valeur, "display_name"):
                # Un regroupement sur un many2one vide renvoie un recordset
                # vide : « Non précisé » est plus parlant qu'un tiret.
                libelle = valeur.display_name or "Non précisé"
            else:
                libelle = valeur or "Non précisé"
            lignes.append({"label": libelle, "value": round(mesure or 0, 1)})
        lignes.sort(key=lambda r: r["value"], reverse=True)
        # attach_pct ajoute le pourcentage attendu par les barres horizontales :
        # sans lui, toutes les barres s'afficheraient à largeur nulle.
        return attach_pct(lignes[:limite])

    def _kd_app(self, cle, libelle, icone, modele_requis, constructeur, erreurs):
        """Construit une section sous filet, ou l'écarte proprement."""
        if modele_requis and modele_requis not in self.env:
            return None
        try:
            section = constructeur()
        except AccessError:
            return {"key": cle, "label": libelle, "icon": icone, "available": False,
                    "empty": "Vous n'avez pas accès aux données de cette application.",
                    "kpis": [], "bars": []}
        except Exception:  # noqa: BLE001 — une section ne doit jamais casser l'écran
            _logger.exception("Tableau de bord Kaydan — section « %s »", libelle)
            erreurs[libelle] = "Erreur interne : voir le journal du serveur."
            return None
        section.update({"key": cle, "label": libelle, "icon": icone, "available": True})
        section.setdefault("kpis", [])
        section.setdefault("bars", [])
        return section

    # ------------------------------------------------------------------
    #  Sections par application
    # ------------------------------------------------------------------
    def _kd_app_commercial(self, company_ids, today):
        comp = self._kd_scope(company_ids)
        Lead = self.env["crm.lead"]
        ouvert = comp + [("type", "=", "opportunity"), ("active", "=", True)]
        n_ouvert = Lead.search_count(ouvert)
        revenu = self._kd_somme("crm.lead", ouvert, "expected_revenue")
        depuis = today - relativedelta(days=30)
        gagnees = Lead.search_count(
            comp + [("stage_id.is_won", "=", True), ("date_closed", ">=", depuis)])
        return {
            "empty": "Aucune opportunité n'est enregistrée. Le pipeline apparaîtra "
                     "dès la première opportunité créée dans CRM.",
            "kpis": [
                {"label": "Opportunités ouvertes", "value": n_ouvert},
                {"label": "Revenu attendu", "value": self._kd_montant(revenu)},
                {"label": "Gagnées (30 jours)", "value": gagnees},
            ],
            "bars": [{"title": "Pipeline par étape",
                      "items": self._kd_barres("crm.lead", ouvert, "stage_id")}],
            "is_empty": not n_ouvert and not gagnees,
        }

    def _kd_app_ventes(self, company_ids, today):
        comp = self._kd_scope(company_ids)
        Order = self.env["sale.order"]
        devis = Order.search_count(comp + [("state", "in", ("draft", "sent"))])
        confirmees = comp + [("state", "=", "sale")]
        n_conf = Order.search_count(confirmees)
        montant = self._kd_somme("sale.order", confirmees, "amount_total")
        return {
            "empty": "Aucun devis ni commande. Ces indicateurs se rempliront dès "
                     "la première vente enregistrée.",
            "kpis": [
                {"label": "Devis en cours", "value": devis},
                {"label": "Commandes confirmées", "value": n_conf},
                {"label": "Montant commandé", "value": self._kd_montant(montant)},
            ],
            "bars": [{"title": "Commandes par client",
                      "items": self._kd_barres("sale.order", confirmees,
                                               "partner_id", "amount_total:sum")}],
            "is_empty": not devis and not n_conf,
        }

    def _kd_app_facturation(self, company_ids, today):
        comp = self._kd_scope(company_ids)
        Move = self.env["account.move"]
        clients = comp + [("move_type", "in", ("out_invoice", "out_refund"))]
        brouillon = Move.search_count(clients + [("state", "=", "draft")])
        postees = clients + [("state", "=", "posted")]
        n_post = Move.search_count(postees)
        du = self._kd_somme("account.move",
                            postees + [("payment_state", "in", ("not_paid", "partial"))],
                            "amount_residual")
        retard = Move.search_count(
            postees + [("invoice_date_due", "<", today),
                       ("payment_state", "in", ("not_paid", "partial"))])
        return {
            "empty": "Aucune facture client. Les encours apparaîtront dès la "
                     "première facture comptabilisée.",
            "kpis": [
                {"label": "Factures brouillon", "value": brouillon},
                {"label": "Factures comptabilisées", "value": n_post},
                {"label": "Reste à encaisser", "value": self._kd_montant(du)},
                {"label": "Échues impayées", "value": retard,
                 "level": "danger" if retard else ""},
            ],
            "bars": [{"title": "Encours par société",
                      "items": self._kd_barres("account.move", postees,
                                               "company_id", "amount_residual:sum")}],
            "is_empty": not brouillon and not n_post,
        }

    def _kd_app_projets(self, company_ids, today):
        comp = self._kd_scope(company_ids)
        Project = self.env["project.project"]
        Task = self.env["project.task"]
        # `is_closed` n'est pas stocké : on s'appuie sur `state`, qui l'est.
        ouvertes = comp + [("state", "not in", ("1_done", "1_canceled"))]
        n_projets = Project.search_count(comp + [("active", "=", True)])
        n_taches = Task.search_count(ouvertes)
        # date_deadline est un datetime : on borne au début de la journée.
        retard = Task.search_count(
            ouvertes + [("date_deadline", "!=", False), ("date_deadline", "<", today)])
        return {
            "empty": "Aucun projet actif. Les tâches et les retards apparaîtront "
                     "dès la création d'un projet.",
            "kpis": [
                {"label": "Projets actifs", "value": n_projets},
                {"label": "Tâches ouvertes", "value": n_taches},
                {"label": "Tâches en retard", "value": retard,
                 "level": "danger" if retard else ""},
            ],
            "bars": [{"title": "Tâches ouvertes par projet",
                      "items": self._kd_barres("project.task", ouvertes, "project_id")}],
            "is_empty": not n_projets and not n_taches,
        }

    def _kd_app_recrutement(self, company_ids, today):
        comp = self._kd_scope(company_ids)
        Job = self.env["hr.job"]
        Applicant = self.env["hr.applicant"]
        a_pourvoir = int(self._kd_somme("hr.job", comp, "no_of_recruitment"))
        en_cours = comp + [("active", "=", True)]
        n_cand = Applicant.search_count(en_cours)
        return {
            "empty": "Aucun poste ouvert ni candidature. Ouvrez un recrutement "
                     "depuis l'application Recrutement pour alimenter ce bloc.",
            "kpis": [
                {"label": "Postes à pourvoir", "value": a_pourvoir},
                {"label": "Candidatures en cours", "value": n_cand},
                {"label": "Postes décrits", "value": Job.search_count(comp)},
            ],
            "bars": [{"title": "Candidatures par étape",
                      "items": self._kd_barres("hr.applicant", en_cours, "stage_id")}],
            "is_empty": not a_pourvoir and not n_cand,
        }

    def _kd_app_presences(self, company_ids, today):
        Att = self.env["hr.attendance"]
        # hr.attendance ne porte pas company_id : on passe par l'employé.
        perimetre = [("employee_id.company_id", "in", company_ids)]
        presents = Att.search_count(perimetre + [("check_out", "=", False)])
        debut_mois = today.replace(day=1)
        heures = self._kd_somme("hr.attendance",
                                perimetre + [("check_in", ">=", debut_mois)],
                                "worked_hours")
        return {
            "empty": "Aucun pointage enregistré. Ce bloc se remplira dès les "
                     "premières entrées et sorties saisies.",
            "kpis": [
                {"label": "Présents maintenant", "value": presents},
                {"label": "Heures pointées ce mois", "value": round(heures, 1)},
            ],
            "bars": [],
            "is_empty": not presents and not heures,
        }

    def _kd_app_depenses(self, company_ids, today):
        comp = self._kd_scope(company_ids)
        Sheet = self.env["hr.expense.sheet"]
        a_approuver = Sheet.search_count(comp + [("state", "=", "submit")])
        a_payer = comp + [("state", "in", ("approve", "post"))]
        n_payer = Sheet.search_count(a_payer)
        montant = self._kd_somme("hr.expense.sheet", a_payer, "total_amount")
        return {
            "empty": "Aucune note de frais. Ce bloc se remplira dès la première "
                     "note soumise par un salarié.",
            "kpis": [
                {"label": "À approuver", "value": a_approuver,
                 "level": "warning" if a_approuver else ""},
                {"label": "À rembourser", "value": n_payer},
                {"label": "Montant à rembourser", "value": self._kd_montant(montant)},
            ],
            "bars": [{"title": "À rembourser par société",
                      "items": self._kd_barres("hr.expense.sheet", a_payer,
                                               "company_id", "total_amount:sum")}],
            "is_empty": not a_approuver and not n_payer,
        }

    # ------------------------------------------------------------------
    #  Assemblage
    # ------------------------------------------------------------------
    @api.model
    def _kd_apps(self, company_ids, today, erreurs):
        definitions = [
            ("commercial", "Commercial", "fa-bullseye", "crm.lead", self._kd_app_commercial),
            ("ventes", "Ventes", "fa-shopping-cart", "sale.order", self._kd_app_ventes),
            ("facturation", "Facturation", "fa-file-text-o", "account.move", self._kd_app_facturation),
            ("projets", "Projets", "fa-tasks", "project.task", self._kd_app_projets),
            ("recrutement", "Recrutement", "fa-user-plus", "hr.applicant", self._kd_app_recrutement),
            ("presences", "Présences", "fa-clock-o", "hr.attendance", self._kd_app_presences),
            ("depenses", "Notes de frais", "fa-credit-card", "hr.expense.sheet", self._kd_app_depenses),
        ]
        sections = []
        for cle, libelle, icone, modele, fabrique in definitions:
            section = self._kd_app(cle, libelle, icone, modele,
                                   lambda f=fabrique: f(company_ids, today), erreurs)
            if section:
                sections.append(section)
        return {"sections": sections}
