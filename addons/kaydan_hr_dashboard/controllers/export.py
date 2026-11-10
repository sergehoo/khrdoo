# -*- coding: utf-8 -*-
"""Export des données du tableau de bord RH (CSV et XLSX).

Garde-fous volontaires, dans l'ordre où ils sont appliqués :

1. ``auth="user"`` — aucune route anonyme.
2. Groupe **Ressources humaines** exigé.
3. Groupe **Autoriser l'export** (``base.group_allow_export``) exigé : un
   export maison ne doit pas contourner la garde qu'Odoo pose nativement sur
   ses propres exports.
4. Les jeux contenant des données personnelles (n° CNPS, date de naissance,
   situation matrimoniale, enfants, téléphone privé) exigent en plus le groupe
   **Responsable RH** (``hr.group_hr_manager``).
5. **Catalogue fermé** : le client envoie une clé de jeu, jamais un nom de
   modèle ni une liste de champs. Aucune injection de domaine possible.
6. Périmètre société identique à celui de l'écran, via ``_kd_company_ids``.
7. Toute lecture passe par l'ORM avec les droits de l'utilisateur courant :
   ni ``sudo()``, ni SQL brut. Ce qu'il ne peut pas voir n'entre pas dans le
   fichier.
8. Neutralisation de l'injection de formule CSV.
"""
import csv
import io
import logging

from dateutil.relativedelta import relativedelta

from odoo import fields, http
from odoo.exceptions import AccessError
from odoo.http import request

_logger = logging.getLogger(__name__)

try:  # présent dans l'image officielle Odoo 18 ; on dégrade proprement sinon
    from odoo.tools.misc import xlsxwriter
except ImportError:  # pragma: no cover
    xlsxwriter = None

# Caractères qui transforment une cellule en formule dans Excel / LibreOffice.
DEBUTS_DANGEREUX = ("=", "+", "-", "@", "\t", "\r")


def _assainir(valeur):
    """Rend une valeur sûre et lisible dans un tableur francophone."""
    if valeur is None or valeur is False:
        return ""
    if isinstance(valeur, (int, float)):
        return valeur
    texte = str(valeur)
    # Une cellule qui commence par = devient une formule à l'ouverture : on la
    # préfixe d'une apostrophe, qui n'apparaît pas à l'écran dans Excel.
    if texte[:1] in DEBUTS_DANGEREUX:
        texte = "'" + texte
    return texte


class KaydanHrExport(http.Controller):

    # ------------------------------------------------------------------
    #  Catalogue fermé
    # ------------------------------------------------------------------
    def _catalogue(self):
        return {
            "personnel": {
                "titre": "Répertoire du personnel",
                "sensible": True,
                "constructeur": self._jeu_personnel,
            },
            "echeances": {
                "titre": "Contrats à échéance",
                "sensible": False,
                "constructeur": self._jeu_echeances,
            },
            "mouvements": {
                "titre": "Entrées et sorties",
                "sensible": False,
                "constructeur": self._jeu_mouvements,
            },
            "conges": {
                "titre": "Congés",
                "sensible": False,
                "constructeur": self._jeu_conges,
            },
            "indicateurs": {
                "titre": "Indicateurs du tableau de bord",
                "sensible": False,
                "constructeur": self._jeu_indicateurs,
            },
        }

    # ------------------------------------------------------------------
    #  Jeux de données
    # ------------------------------------------------------------------
    def _jeu_personnel(self, company_ids, horizon):
        """Le format du fichier Excel utilisé par les RH Kaydan."""
        Employee = request.env["hr.employee"]
        entetes = ["Nom", "Matricule", "Société", "Département", "Poste", "Catégorie",
                   "Date de naissance", "Genre", "Situation matrimoniale",
                   "Nombre d'enfants", "Nationalité", "N° CNPS", "Téléphone",
                   "Date d'embauche", "Type de contrat", "Début de contrat",
                   "Fin de contrat", "Date de départ"]
        genres = {"male": "Masculin", "female": "Féminin", "other": "Autre"}
        situations = {"single": "Célibataire", "married": "Marié(e)",
                      "cohabitant": "Concubinage", "widower": "Veuf/Veuve",
                      "divorced": "Divorcé(e)"}

        employes = Employee.with_context(active_test=False).search(
            [("company_id", "in", company_ids)], order="name")

        # Une seule lecture des contrats pour tout le fichier : on évite
        # 744 accès à employee.contract_id.
        contrats = {}
        if "hr.contract" in request.env:
            try:
                for c in request.env["hr.contract"].search_read(
                        [("employee_id", "in", employes.ids)],
                        ["employee_id", "date_start", "date_end", "contract_type_id", "state"],
                        order="date_start asc"):
                    emp = c["employee_id"][0]
                    courant = contrats.get(emp)
                    # On retient le contrat en cours, à défaut le plus récent.
                    if courant is None or c["state"] == "open":
                        contrats[emp] = c
            except AccessError:
                # Un refus de droits ne doit pas se déguiser en « aucun
                # contrat » : la colonne est explicitement marquée.
                contrats = {"__refus__": True}

        refus = contrats.pop("__refus__", False)
        lignes = []
        for e in employes:
            c = contrats.get(e.id) or {}
            marque = "(droits insuffisants)" if refus else ""
            lignes.append([
                e.name,
                e.identification_id or "",
                e.company_id.name or "",
                e.department_id.name or "",
                e.job_id.name or e.job_title or "",
                ", ".join(e.category_ids.mapped("name")),
                fields.Date.to_string(e.birthday) if e.birthday else "",
                genres.get(e.gender, "") if "gender" in Employee._fields else "",
                situations.get(e.marital, ""),
                e.children or 0,
                e.country_id.name or "",
                e.ssnid or "",
                e.work_phone or "",
                fields.Date.to_string(c["date_start"]) if c.get("date_start") else marque,
                (c["contract_type_id"][1] if c.get("contract_type_id") else marque),
                fields.Date.to_string(c["date_start"]) if c.get("date_start") else marque,
                fields.Date.to_string(c["date_end"]) if c.get("date_end") else "",
                fields.Date.to_string(e.departure_date) if e.departure_date else "",
            ])
        return entetes, lignes

    def _jeu_echeances(self, company_ids, horizon):
        if "hr.contract" not in request.env:
            return ["Information"], [["Le module Contrats n'est pas disponible."]]
        Contract = request.env["hr.contract"]
        today = fields.Date.context_today(request.env.user)
        limite = today + relativedelta(days=horizon)
        domaine = [("company_id", "in", company_ids), ("state", "=", "open"),
                   ("date_end", "!=", False), ("date_end", "<=", limite)]
        entetes = ["Statut", "Employé", "Matricule", "Société", "Département", "Poste",
                   "Type de contrat", "Début", "Fin", "Jours restants", "Téléphone"]
        lignes = []
        for c in Contract.search(domaine, order="date_end asc"):
            jours = (c.date_end - today).days
            lignes.append([
                "Dépassé" if jours < 0 else "À échéance",
                c.employee_id.name or "",
                c.employee_id.identification_id or "",
                c.company_id.name or "",
                c.department_id.name or c.employee_id.department_id.name or "",
                c.job_id.name or c.employee_id.job_title or "",
                c.contract_type_id.name or "",
                fields.Date.to_string(c.date_start) if c.date_start else "",
                fields.Date.to_string(c.date_end),
                jours,
                c.employee_id.work_phone or "",
            ])
        return entetes, lignes

    def _jeu_mouvements(self, company_ids, horizon):
        Employee = request.env["hr.employee"].with_context(active_test=False)
        entetes = ["Employé", "Matricule", "Société", "Département", "Poste",
                   "Date d'embauche", "Date de départ", "Motif de départ", "Statut"]
        embauches = {}
        if "hr.contract" in request.env:
            try:
                for c in request.env["hr.contract"].search_read(
                        [("company_id", "in", company_ids)],
                        ["employee_id", "date_start"], load=False):
                    emp, d = c["employee_id"], c["date_start"]
                    if emp and d and (emp not in embauches or d < embauches[emp]):
                        embauches[emp] = d
            except AccessError:
                embauches = {}
        lignes = []
        for e in Employee.search([("company_id", "in", company_ids)], order="name"):
            d = embauches.get(e.id)
            lignes.append([
                e.name, e.identification_id or "", e.company_id.name or "",
                e.department_id.name or "", e.job_id.name or e.job_title or "",
                fields.Date.to_string(d) if d else "",
                fields.Date.to_string(e.departure_date) if e.departure_date else "",
                e.departure_reason_id.name or "",
                "Sorti" if e.departure_date else "Présent",
            ])
        return entetes, lignes

    def _jeu_conges(self, company_ids, horizon):
        if "hr.leave" not in request.env:
            return ["Information"], [["Le module Congés n'est pas disponible."]]
        Leave = request.env["hr.leave"]
        etats = dict(Leave._fields["state"].selection)
        entetes = ["Employé", "Société", "Département", "Type de congé",
                   "Du", "Au", "Nombre de jours", "Statut", "Demandé le"]
        lignes = []
        for l in Leave.search([("employee_id.company_id", "in", company_ids)],
                              order="request_date_from desc"):
            lignes.append([
                l.employee_id.name or "",
                l.employee_id.company_id.name or "",
                l.department_id.name or "",
                l.holiday_status_id.name or "",
                fields.Date.to_string(l.request_date_from) if l.request_date_from else "",
                fields.Date.to_string(l.request_date_to) if l.request_date_to else "",
                l.number_of_days or 0,
                etats.get(l.state, l.state or ""),
                fields.Date.to_string(l.create_date.date()) if l.create_date else "",
            ])
        if not lignes:
            lignes = [["Aucun congé enregistré à ce jour."] + [""] * (len(entetes) - 1)]
        return entetes, lignes

    def _jeu_indicateurs(self, company_ids, horizon):
        """Export à plat de l'écran : une ligne par valeur affichée."""
        donnees = request.env["hr.employee"].get_kaydan_dashboard_data(
            None, {"alert_days": horizon})
        entetes = ["Section", "Indicateur", "Valeur"]
        lignes = []

        for cle, valeur in (donnees.get("kpis") or {}).items():
            lignes.append(["Indicateurs clés", cle, valeur if valeur is not None else ""])

        def aplatir(section, bloc):
            for cle, valeur in (bloc or {}).items():
                if isinstance(valeur, list):
                    for item in valeur:
                        if isinstance(item, dict) and "label" in item:
                            lignes.append([section, "%s — %s" % (cle, item["label"]),
                                           item.get("value", "")])
                elif isinstance(valeur, dict):
                    for k, v in valeur.items():
                        if not isinstance(v, (list, dict)):
                            lignes.append([section, "%s.%s" % (cle, k),
                                           v if v is not None else ""])
                elif not isinstance(valeur, bool):
                    lignes.append([section, cle, valeur if valeur is not None else ""])

        aplatir("Répartitions", donnees.get("distribution"))
        aplatir("Contrats et alertes", donnees.get("contracts"))
        aplatir("Mouvements", donnees.get("movements"))
        aplatir("Congés", donnees.get("leaves"))
        for l in (donnees.get("quality") or {}).get("rows", []):
            lignes.append(["Qualité du référentiel", l["label"], l["value"]])
        return entetes, lignes

    # ------------------------------------------------------------------
    #  Rendu des fichiers
    # ------------------------------------------------------------------
    def _csv(self, entetes, lignes):
        tampon = io.StringIO()
        # Point-virgule et BOM : c'est ce qu'attend Excel en configuration
        # francophone, sinon tout le fichier atterrit dans une seule colonne.
        graveur = csv.writer(tampon, delimiter=";", quoting=csv.QUOTE_MINIMAL,
                             lineterminator="\r\n")
        graveur.writerow(entetes)
        for ligne in lignes:
            graveur.writerow([_assainir(v) for v in ligne])
        return ("﻿" + tampon.getvalue()).encode("utf-8"), "text/csv;charset=utf-8"

    def _xlsx(self, titre, entetes, lignes):
        tampon = io.BytesIO()
        classeur = xlsxwriter.Workbook(tampon, {"in_memory": True,
                                                "default_date_format": "dd/mm/yyyy"})
        feuille = classeur.add_worksheet(titre[:31])
        gras = classeur.add_format({"bold": True, "bg_color": "#2B2B2B",
                                    "font_color": "#FFFFFF", "border": 1})
        for col, entete in enumerate(entetes):
            feuille.write(0, col, entete, gras)
            feuille.set_column(col, col, max(len(entete) + 4, 14))
        for n, ligne in enumerate(lignes, start=1):
            for col, valeur in enumerate(ligne):
                valeur = _assainir(valeur)
                if isinstance(valeur, (int, float)):
                    feuille.write_number(n, col, valeur)
                else:
                    # write_string, jamais write() : write() réinterprète une
                    # chaîne qui ressemble à une date ou à un nombre et peut
                    # mutiler un matricule comme « 00117 ».
                    feuille.write_string(n, col, valeur)
        feuille.freeze_panes(1, 0)
        feuille.autofilter(0, 0, max(len(lignes), 1), len(entetes) - 1)
        classeur.close()
        return (tampon.getvalue(),
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

    # ------------------------------------------------------------------
    #  Route
    # ------------------------------------------------------------------
    @http.route("/kaydan_hr_dashboard/export", type="http", auth="user",
                methods=["POST"], csrf=True)
    def export(self, dataset=None, company_id=None, alert_days=None,
               format="xlsx", **kw):
        utilisateur = request.env.user
        if not utilisateur.has_group("hr.group_hr_user"):
            raise AccessError("Export réservé aux utilisateurs des Ressources humaines.")
        if not utilisateur.has_group("base.group_allow_export"):
            raise AccessError(
                "Votre compte n'a pas le droit d'exporter des données. "
                "Demandez le groupe « Autoriser l'export » à votre administrateur.")

        catalogue = self._catalogue()
        jeu = catalogue.get(dataset)
        if jeu is None:
            raise AccessError("Jeu de données inconnu.")
        if jeu["sensible"] and not utilisateur.has_group("hr.group_hr_manager"):
            raise AccessError(
                "Ce fichier contient des données personnelles (n° CNPS, date de "
                "naissance, situation familiale). Il est réservé aux responsables RH.")

        Employee = request.env["hr.employee"]
        company_ids = Employee._kd_company_ids(company_id or None)
        horizon = Employee._kd_horizon(alert_days)
        # Les règles multi-sociétés lisent le contexte : sans cette ligne, le
        # fichier pourrait être plus large ou plus étroit que l'écran.
        request.update_env(context=dict(request.env.context,
                                        allowed_company_ids=company_ids))

        entetes, lignes = jeu["constructeur"](company_ids, horizon)

        portee = "groupe"
        if company_id:
            societe = request.env["res.company"].browse(int(company_id))
            portee = (societe.name or "societe").replace(" ", "_")[:24]
        base = "kaydan_%s_%s_%s" % (dataset, portee,
                                    fields.Date.to_string(fields.Date.context_today(utilisateur)).replace("-", ""))

        if format == "xlsx" and xlsxwriter is not None:
            contenu, mime = self._xlsx(jeu["titre"], entetes, lignes)
            nom = base + ".xlsx"
        else:
            contenu, mime = self._csv(entetes, lignes)
            nom = base + ".csv"

        _logger.info("Export Kaydan « %s » par %s : %d lignes, %d société(s)",
                     dataset, utilisateur.login, len(lignes), len(company_ids))
        return request.make_response(contenu, headers=[
            ("Content-Type", mime),
            ("Content-Disposition", http.content_disposition(nom)),
            ("Content-Length", len(contenu)),
        ])
