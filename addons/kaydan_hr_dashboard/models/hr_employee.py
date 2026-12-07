# -*- coding: utf-8 -*-
"""Indicateurs du tableau de bord RH Kaydan.

Principes tenus dans tout ce fichier :

* **Une seule requête par agrégat.** Aucune boucle Python ne doit interroger la
  base par employé : la production compte 744 employés et 740 contrats.
  On privilégie ``_read_group`` (qui renvoie des *tuples* en Odoo 18) et, quand
  un calcul ne se fait pas en SQL, un unique ``search_read`` suivi d'un
  traitement en mémoire.
* **Aucune section ne peut faire tomber le tableau.** Chaque bloc passe par
  ``_kd_section`` : une ``AccessError`` devient un message lisible, toute autre
  exception est journalisée et neutralisée. Le reste de l'écran s'affiche.
* **La date d'embauche est ``min(date_start)`` des contrats**, jamais
  ``create_date`` : les 639 fiches importées en masse le 2026-11-10 portent
  toutes cette date de création, ce qui rendait les anciennes séries fausses.
  On n'utilise pas non plus ``first_contract_date`` comme pivot : ce champ
  s'appuie sur ``remove_gap()`` et décale l'embauche d'un salarié réembauché
  après une coupure. Les deux coïncident sur la base actuelle (vérifié), mais
  ``min(date_start)`` reste stable dans le temps et donne la même valeur que
  l'export, ce qui évite que le fichier et l'écran se contredisent.
* **Compatibilité Odoo 19.** ``hr_contract`` y disparaît au profit de
  ``hr.version`` et ``hr.employee.gender`` est supprimé : chaque usage est
  gardé par un test d'existence, comme le faisait déjà la version précédente.
"""
import logging
from datetime import date

from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError

_logger = logging.getLogger(__name__)

# Libellés français figés : on ne dépend pas de la langue de l'utilisateur,
# l'interface du tableau de bord est en français pour tout le monde.
MOIS_FR = ("janv.", "févr.", "mars", "avr.", "mai", "juin",
           "juil.", "août", "sept.", "oct.", "nov.", "déc.")

ETAT_CONTRAT_FR = {
    "draft": "Brouillon",
    "open": "En cours",
    "close": "Terminé",
    "cancel": "Annulé",
    False: "Sans état",
}

GENRE_FR = {"male": "Hommes", "female": "Femmes", "other": "Autre", False: "Non renseigné"}

SITUATION_FR = {
    "single": "Célibataire", "married": "Marié(e)", "cohabitant": "Concubinage",
    "widower": "Veuf/Veuve", "divorced": "Divorcé(e)", False: "Non renseignée",
}

# Horizons proposés pour l'alerte de rupture. Le client ne peut en demander
# d'autre : la valeur reçue est ramenée au plus proche de cette liste.
HORIZONS = (30, 60, 90, 180)

TRANCHES_ANCIENNETE = (
    ("Moins d'un an", 0, 1),
    ("1 à 3 ans", 1, 3),
    ("3 à 5 ans", 3, 5),
    ("5 à 10 ans", 5, 10),
    ("10 ans et plus", 10, 200),
)

TRANCHES_AGE = (
    ("Moins de 25 ans", 0, 25),
    ("25 à 34 ans", 25, 35),
    ("35 à 44 ans", 35, 45),
    ("45 à 54 ans", 45, 55),
    ("55 ans et plus", 55, 200),
)

MAX_LIGNES = 12  # lignes affichées dans les listes détaillées


def mois_court(d):
    """« nov. 26 » — libellé de mois court, stable et francophone."""
    return "%s %02d" % (MOIS_FR[d.month - 1], d.year % 100)


def fin_de_mois(d):
    """Dernier jour du mois contenant *d*."""
    return d + relativedelta(day=31)


def attach_pct(items):
    """Ajoute à chaque ``{label, value}`` un ``pct`` (0-100) relatif au maximum.

    C'est la forme unique attendue par le composant de barres horizontales :
    tout bloc qui renvoie une liste doit passer par ici.
    """
    mx = max((abs(i.get("value") or 0) for i in items), default=0) or 1
    for i in items:
        i["pct"] = round(abs(i.get("value") or 0) / mx * 100)
    return items


class HrEmployee(models.Model):
    _inherit = "hr.employee"

    # ------------------------------------------------------------------
    #  Socle : périmètre, filet de sécurité
    # ------------------------------------------------------------------
    @api.model
    def _kd_company_ids(self, company_id=None):
        """Périmètre société du tableau de bord.

        Par défaut on couvre **toutes les sociétés autorisées de
        l'utilisateur**, et non les seules sociétés cochées dans le commutateur
        Odoo. Sans cela, un utilisateur dont la session n'a qu'une société
        activée voyait « Effectif total : 2 » alors que la base en compte 744.

        C'est sûr : ``env.companies`` refuse de lui-même toute société hors de
        ``user.company_ids`` (AccessError), et les règles d'enregistrement
        multi-sociétés continuent de s'appliquer normalement.
        """
        autorisees = self.env.user.company_ids
        if company_id:
            try:
                demandee = autorisees.filtered(lambda c: c.id == int(company_id))
            except (TypeError, ValueError):
                demandee = autorisees.browse()
            # Un identifiant inconnu ou interdit ne doit pas lever MissingError
            # sur une méthode RPC publique : on retombe silencieusement sur le
            # périmètre complet.
            if demandee:
                return demandee.ids
        return autorisees.ids or self.env.companies.ids

    @api.model
    def _kd_section(self, nom, fonction, erreurs, defaut):
        """Exécute un bloc sous filet. Jamais d'exception vers le client."""
        try:
            return fonction()
        except AccessError:
            erreurs[nom] = "Vous n'avez pas les droits nécessaires sur ces données."
            return defaut
        except Exception:  # noqa: BLE001 — on protège tout l'écran, volontairement
            _logger.exception("Tableau de bord Kaydan — échec du bloc « %s »", nom)
            erreurs[nom] = "Erreur interne : le détail est dans le journal du serveur."
            return defaut

    @api.model
    def _kd_horizon(self, alert_days):
        """Ramène l'horizon demandé par le client à une valeur autorisée."""
        try:
            demande = int(alert_days)
        except (TypeError, ValueError):
            return HORIZONS[0]
        return min(HORIZONS, key=lambda h: abs(h - demande))

    # ------------------------------------------------------------------
    #  Lecture unique des contrats
    # ------------------------------------------------------------------
    @api.model
    def _kd_contract_rows(self, company_ids):
        """Charge **en une seule requête** les contrats du périmètre.

        Ces lignes brutes alimentent trois blocs (contrats, alertes,
        mouvements). ``load=False`` évite de résoudre les libellés des
        many2one, inutiles pour des agrégats.

        Renvoie ``None`` si le modèle n'existe pas (Odoo 19) — l'appelant
        bascule alors sur ``hr.version``.
        """
        if "hr.contract" not in self.env:
            return None
        return self.env["hr.contract"].search_read(
            [("company_id", "in", company_ids)],
            ["employee_id", "company_id", "date_start", "date_end", "state", "trial_date_end"],
            load=False,
        )

    @staticmethod
    def _kd_embauches(rows):
        """{employé: date de première embauche} = min(date_start) par employé."""
        out = {}
        for r in rows:
            emp, deb = r["employee_id"], r["date_start"]
            if not emp or not deb:
                continue
            if emp not in out or deb < out[emp]:
                out[emp] = deb
        return out

    @staticmethod
    def _kd_couverture(rows):
        """{employé: fin de couverture contractuelle}.

        ``None`` signifie « couvert sans terme » (contrat sans date de fin).
        Sert au mur des échéances : combien de personnes restent sous contrat
        à la fin de chaque mois si rien n'est renouvelé.
        """
        out = {}
        for r in rows:
            if r["state"] != "open" or not r["employee_id"]:
                continue
            emp = r["employee_id"]
            # L'ORM renvoie False — et non None — pour une date vide lue avec
            # load=False : on normalise, sinon la comparaison plus bas porte sur
            # un booléen et lève un TypeError.
            fin = r["date_end"] or None
            if emp in out and out[emp] is None:
                continue  # déjà couvert sans terme
            if fin is None:
                out[emp] = None
            elif emp not in out or fin > out[emp]:
                out[emp] = fin
        return out

    # ------------------------------------------------------------------
    #  Bloc 1 — Contrats et alerte de rupture
    # ------------------------------------------------------------------
    @api.model
    def _kd_contracts(self, company_ids, today, horizon_jours, rows):
        Contract = self.env["hr.contract"]
        limite = today + relativedelta(days=horizon_jours)
        mois_courant = today.replace(day=1)

        socle = [("company_id", "in", company_ids), ("state", "=", "open")]
        dates = socle + [("date_end", "!=", False)]
        # Deux domaines SÉPARÉS, et c'est essentiel : un domaine unique trié par
        # date croissante avec une limite n'afficherait que les échéances les
        # plus anciennement dépassées, jamais celles « à venir dans xx jours »
        # que l'utilisateur demande.
        dom_a_venir = dates + [("date_end", ">=", today), ("date_end", "<=", limite)]
        dom_depasse = dates + [("date_end", "<", today)]

        n_a_venir = Contract.search_count(dom_a_venir)
        n_depasse = Contract.search_count(dom_depasse)

        champs = ["employee_id", "company_id", "job_id", "contract_type_id", "date_end"]

        def lignes(domaine, ordre, limit):
            out = []
            for c in Contract.search_read(domaine, champs, order=ordre, limit=limit):
                fin = c["date_end"]
                out.append({
                    "id": c["id"],
                    "employee_id": c["employee_id"][0] if c["employee_id"] else False,
                    "employee": c["employee_id"][1] if c["employee_id"] else "—",
                    "company": c["company_id"][1] if c["company_id"] else "—",
                    "job": c["job_id"][1] if c["job_id"] else "—",
                    "type": c["contract_type_id"][1] if c["contract_type_id"] else "—",
                    "date": fields.Date.to_string(fin),
                    "days": (fin - today).days if fin else 0,
                })
            return out

        # Les dépassés se lisent du plus ancien au plus récent : le contrat
        # expiré depuis le plus longtemps est le plus exposé juridiquement.
        a_venir = lignes(dom_a_venir, "date_end asc, id asc", MAX_LIGNES)
        depasses = lignes(dom_depasse, "date_end asc, id asc", MAX_LIGNES)

        # Charge d'échéances par société, sur l'ensemble dépassé + horizon
        dom_alerte = dates + [("date_end", "<=", limite)]
        par_societe = attach_pct(sorted(
            [{"label": c.name if c else "—", "value": n}
             for c, n in Contract._read_group(dom_alerte, ["company_id"], ["__count"])],
            key=lambda r: r["value"], reverse=True,
        ))

        # Échéancier des 12 prochains mois (on borne au mois courant : le passé
        # est déjà compté dans « dépassées »).
        brut = dict(
            (d, n) for d, n in
            Contract._read_group(dates + [("date_end", ">=", mois_courant)],
                                 ["date_end:month"], ["__count"])
            if d
        )
        echeancier = []
        for i in range(12):
            m = mois_courant + relativedelta(months=i)
            echeancier.append({"label": mois_court(m), "value": brut.get(m, 0)})

        # Mur des échéances : effectif encore sous contrat à la fin de chaque
        # mois si rien n'est renouvelé. C'est la lecture décisionnelle de
        # l'alerte — un chef de chantier raisonne en personnes, pas en contrats.
        couverture = self._kd_couverture(rows or [])
        mur = []
        for i in range(12):
            fin_mois = fin_de_mois(mois_courant + relativedelta(months=i))
            mur.append({
                "label": mois_court(fin_mois),
                "value": sum(1 for f in couverture.values() if f is None or f >= fin_mois),
            })

        # Fins de période d'essai dans l'horizon
        dom_essai = socle + [("trial_date_end", "!=", False), ("trial_date_end", "<=", limite)]
        n_essai = Contract.search_count(dom_essai)

        # Répartition des contrats
        par_etat = attach_pct(sorted(
            [{"label": ETAT_CONTRAT_FR.get(e, e or "Sans état"), "value": n}
             for e, n in Contract._read_group([("company_id", "in", company_ids)],
                                              ["state"], ["__count"])],
            key=lambda r: r["value"], reverse=True,
        ))
        n_ouverts = Contract.search_count(socle)
        n_terme = Contract.search_count(dates)
        duree = attach_pct([
            {"label": "Durée indéterminée", "value": n_ouverts - n_terme},
            {"label": "Durée déterminée", "value": n_terme},
        ])

        return {
            "available": True,
            "alert_days": horizon_jours,
            "kpis": {
                "due": n_a_venir,
                "overdue": n_depasse,
                "trial": n_essai,
                "open": n_ouverts,
                "fixed_term": n_terme,
                "permanent": n_ouverts - n_terme,
            },
            "due_rows": a_venir,
            "due_more": max(n_a_venir - len(a_venir), 0),
            "overdue_rows": depasses,
            "overdue_more": max(n_depasse - len(depasses), 0),
            "by_company": par_societe,
            "schedule": attach_pct(echeancier),
            "headcount_wall": attach_pct(mur),
            "by_state": par_etat,
            "duration": duree,
        }

    @api.model
    def _kd_contracts_vide(self):
        return {
            "available": False, "alert_days": HORIZONS[0],
            "kpis": {"due": 0, "overdue": 0, "trial": 0,
                     "open": 0, "fixed_term": 0, "permanent": 0},
            "due_rows": [], "due_more": 0, "overdue_rows": [], "overdue_more": 0,
            "by_company": [], "schedule": [], "headcount_wall": [],
            "by_state": [], "duration": [],
        }

    # ------------------------------------------------------------------
    #  Bloc 2 — Mouvements : entrées, sorties, ancienneté, âges
    # ------------------------------------------------------------------
    @api.model
    def _kd_movements(self, company_ids, today, rows):
        Employee = self.env["hr.employee"]
        Tous = Employee.with_context(active_test=False)
        comp = [("company_id", "in", company_ids)]
        mois_courant = today.replace(day=1)

        # --- Entrées : min(date_start) par employé, calculé en mémoire sur la
        # lecture unique des contrats. Repli sur first_contract_date si les
        # contrats ne sont pas lisibles (Odoo 19 ou droits restreints).
        if rows is not None:
            embauches = self._kd_embauches(rows)
            entrees_par_mois = {}
            for d in embauches.values():
                k = d.replace(day=1)
                entrees_par_mois[k] = entrees_par_mois.get(k, 0) + 1
            source_embauche = "contrats"
        else:
            embauches = {}
            entrees_par_mois = {}
            source_embauche = "indisponible"
            if "first_contract_date" in Employee._fields:
                for d, n in Employee._read_group(
                        comp + [("first_contract_date", "!=", False)],
                        ["first_contract_date:month"], ["__count"]):
                    if d:
                        entrees_par_mois[d] = n
                source_embauche = "fiches employé"

        # --- Sorties : les partants sont archivés, d'où active_test=False.
        sorties_par_mois = {}
        total_sorties = 0
        for d, n in Tous._read_group(comp + [("departure_date", "!=", False)],
                                     ["departure_date:month"], ["__count"]):
            if d:
                sorties_par_mois[d] = n
                total_sorties += n

        flux = []
        for i in range(23, -1, -1):
            m = mois_courant - relativedelta(months=i)
            flux.append({
                "label": mois_court(m),
                "hires": entrees_par_mois.get(m, 0),
                "exits": sorties_par_mois.get(m, 0),
            })
        mx = max([max(f["hires"], f["exits"]) for f in flux], default=0) or 1
        for f in flux:
            f["h_pct"] = round(f["hires"] / mx * 100)
            f["x_pct"] = round(f["exits"] / mx * 100)

        # --- Effectif reconstitué : recompté à chaque fin de mois, jamais
        # cumulé — un cumul dérive et peut passer sous zéro.
        departs = {}
        if embauches:
            for e in Tous.search_read(comp + [("departure_date", "!=", False)],
                                      ["departure_date"], load=False):
                departs[e["id"]] = e["departure_date"]
        effectif = []
        for i in range(11, -1, -1):
            fin_m = fin_de_mois(mois_courant - relativedelta(months=i))
            if embauches:
                n = sum(1 for emp, d in embauches.items()
                        if d <= fin_m and (emp not in departs or departs[emp] > fin_m))
            else:
                n = 0
            effectif.append({"label": mois_court(fin_m), "value": n})

        # --- Entrées / sorties sur 12 mois glissants et rotation
        il_y_a_12 = (mois_courant - relativedelta(months=11))
        entrees_12 = sum(v for k, v in entrees_par_mois.items() if k >= il_y_a_12)
        sorties_12 = sum(v for k, v in sorties_par_mois.items() if k >= il_y_a_12)
        valeurs_effectif = [e["value"] for e in effectif if e["value"]]
        moyen = sum(valeurs_effectif) / len(valeurs_effectif) if valeurs_effectif else 0
        # Pas de taux sur un dénominateur nul, et pas de taux sans aucun départ
        # enregistré : un « 0 % » laisserait croire à une stabilité mesurée.
        rotation = round(sorties_12 / moyen * 100, 1) if (moyen and total_sorties) else None

        # --- Ancienneté, depuis la date d'embauche réelle
        anciennete = []
        if embauches:
            for libelle, a, b in TRANCHES_ANCIENNETE:
                n = sum(1 for d in embauches.values()
                        if a <= (today - d).days / 365.25 < b)
                anciennete.append({"label": libelle, "value": n})

        # --- Pyramide des âges (gender est supprimé en Odoo 19)
        ages = []
        if "birthday" in Employee._fields:
            compte = {}
            for d, n in Employee._read_group(comp + [("birthday", "!=", False)],
                                             ["birthday:year"], ["__count"]):
                if not d:
                    continue
                age = today.year - d.year
                for libelle, a, b in TRANCHES_AGE:
                    if a <= age < b:
                        compte[libelle] = compte.get(libelle, 0) + n
                        break
            ages = [{"label": l, "value": compte.get(l, 0)} for l, _, _ in TRANCHES_AGE]

        # --- Motifs de départ
        motifs = sorted(
            [{"label": r.name if r else "Motif non précisé", "value": n}
             for r, n in Tous._read_group(comp + [("departure_date", "!=", False)],
                                          ["departure_reason_id"], ["__count"])],
            key=lambda r: r["value"], reverse=True,
        )[:8]

        return {
            "available": True,
            "source": source_embauche,
            "flow": flux,
            "headcount": attach_pct(effectif),
            "seniority": attach_pct(anciennete),
            "ages": attach_pct(ages),
            "departure_reasons": attach_pct(motifs),
            "kpis": {"hires_12m": entrees_12, "exits_12m": sorties_12,
                     "turnover": rotation, "departures_total": total_sorties},
        }

    @api.model
    def _kd_movements_vide(self):
        return {
            "available": False, "source": "indisponible", "flow": [],
            "headcount": [], "seniority": [], "ages": [], "departure_reasons": [],
            "kpis": {"hires_12m": 0, "exits_12m": 0, "turnover": None, "departures_total": 0},
        }

    # ------------------------------------------------------------------
    #  Bloc 3 — Congés
    # ------------------------------------------------------------------
    @api.model
    def _kd_leaves(self, company_ids, today):
        Leave = self.env["hr.leave"]
        mois_courant = today.replace(day=1)
        debut = mois_courant - relativedelta(months=11)
        comp = [("employee_id.company_id", "in", company_ids)]

        # On s'appuie sur request_date_from / request_date_to, qui sont des
        # champs **Date**. Les champs date_from / date_to sont des datetime en
        # UTC : les utiliser ferait basculer d'un jour les congés en bordure.
        valide = comp + [("state", "=", "validate")]

        par_mois = {}
        demandes = {}
        for d, jours, n in Leave._read_group(
                valide + [("request_date_from", ">=", debut)],
                ["request_date_from:month"], ["number_of_days:sum", "__count"]):
            if d:
                par_mois[d] = jours or 0.0
                demandes[d] = n

        serie = []
        for i in range(11, -1, -1):
            m = mois_courant - relativedelta(months=i)
            serie.append({"label": mois_court(m),
                          "value": round(par_mois.get(m, 0.0), 1),
                          "count": demandes.get(m, 0)})

        debut_annee = date(today.year, 1, 1)
        annee = valide + [("request_date_from", ">=", debut_annee)]

        par_type = attach_pct(sorted(
            [{"label": t.name if t else "Type non précisé", "value": round(j or 0.0, 1)}
             for t, j in Leave._read_group(annee, ["holiday_status_id"], ["number_of_days:sum"])],
            key=lambda r: r["value"], reverse=True,
        ))

        par_departement = attach_pct(sorted(
            [{"label": d.name if d else "Sans département", "value": round(j or 0.0, 1)}
             for d, j in Leave._read_group(annee, ["department_id"], ["number_of_days:sum"])],
            key=lambda r: r["value"], reverse=True,
        )[:10])

        top = attach_pct([
            {"label": e.name, "value": round(j or 0.0, 1)}
            for e, j in Leave._read_group(annee, ["employee_id"], ["number_of_days:sum"],
                                          order="number_of_days:sum DESC", limit=8)
            if e
        ])

        # File d'attente de validation et son ancienneté
        attente_dom = comp + [("state", "in", ("confirm", "validate1"))]
        n_attente = Leave.search_count(attente_dom)
        plus_ancienne = 0
        if n_attente:
            vieille = Leave.search(attente_dom, order="create_date asc", limit=1)
            if vieille.create_date:
                plus_ancienne = (today - vieille.create_date.date()).days

        absents = Leave.search_count(valide + [("request_date_from", "<=", today),
                                               ("request_date_to", ">=", today)])
        fin_semaine = today + relativedelta(days=7)
        semaine = Leave.search_count(valide + [("request_date_from", "<=", fin_semaine),
                                               ("request_date_to", ">=", today)])

        return {
            "available": True,
            "monthly": attach_pct(serie),
            "by_type": par_type,
            "by_department": par_departement,
            "top": top,
            "kpis": {"pending": n_attente, "oldest_pending_days": plus_ancienne,
                     "absent_today": absents, "absent_week": semaine,
                     "days_year": round(sum(v for k, v in par_mois.items()
                                            if k >= debut_annee.replace(day=1)), 1)},
        }

    @api.model
    def _kd_leaves_vide(self):
        return {
            "available": False, "monthly": [], "by_type": [],
            "by_department": [], "top": [],
            "kpis": {"pending": 0, "oldest_pending_days": 0, "absent_today": 0,
                     "absent_week": 0, "days_year": 0},
        }

    # ------------------------------------------------------------------
    #  Bloc 4 — Qualité du référentiel
    # ------------------------------------------------------------------
    @api.model
    def _kd_quality(self, company_ids, total, rows):
        """Anomalies de saisie qui bloquent concrètement l'usage RH.

        Chaque ligne porte un ``domain`` sérialisé : l'interface en fait un
        lien vers la liste Odoo correspondante, pour que le constat débouche
        sur une correction et pas sur un simple chiffre.
        """
        Employee = self.env["hr.employee"]
        comp = [("company_id", "in", company_ids)]

        def ligne(libelle, domaine, explication, niveau="warning"):
            return {
                "label": libelle,
                "value": Employee.search_count(domaine),
                "domain": domaine,
                "hint": explication,
                "level": niveau,
            }

        lignes = []
        if rows is not None:
            couverts = {r["employee_id"] for r in rows
                        if r["state"] == "open" and r["employee_id"]}
            lignes.append({
                "label": "Employés sans contrat en cours",
                "value": max(total - len(couverts), 0),
                "domain": comp + [("id", "not in", list(couverts))],
                "hint": "Aucun contrat à l'état « En cours » ne les couvre.",
                "level": "danger",
            })
        lignes += [
            ligne("Employés sans responsable hiérarchique", comp + [("parent_id", "=", False)],
                  "Sans responsable, aucune demande de congé ne trouve d'approbateur.",
                  "danger"),
            ligne("Employés sans compte utilisateur", comp + [("user_id", "=", False)],
                  "Ils ne peuvent pas se connecter ni déposer de demande eux-mêmes."),
            ligne("Employés sans numéro CNPS", comp + [("ssnid", "=", False)],
                  "Déclaration sociale impossible."),
            ligne("Employés sans date de naissance", comp + [("birthday", "=", False)],
                  "Bloque la pyramide des âges et les contrôles d'âge légal."),
            ligne("Employés sans poste", comp + [("job_id", "=", False)],
                  "Le poste conditionne les organigrammes et les exports."),
            ligne("Employés sans département", comp + [("department_id", "=", False)],
                  "Les ventilations par service les ignorent."),
        ]
        return {"rows": [l for l in lignes if l["value"]], "clean": all(not l["value"] for l in lignes)}

    # ------------------------------------------------------------------
    #  Point d'entrée RPC
    # ------------------------------------------------------------------
    @api.model
    def get_kaydan_dashboard_data(self, company_id=None, options=None):
        """Indicateurs du tableau de bord RH.

        ``options`` est un dictionnaire pour que la signature ne s'allonge plus
        jamais : aujourd'hui ``{"alert_days": 30}``. L'ancien appel positionnel
        ``get_kaydan_dashboard_data(company_id)`` reste valide.
        """
        if not self.env.user.has_group("hr.group_hr_user"):
            raise AccessError("Le tableau de bord RH est réservé aux utilisateurs des Ressources humaines.")

        options = options if isinstance(options, dict) else {}
        horizon = self._kd_horizon(options.get("alert_days", HORIZONS[0]))

        company_ids = self._kd_company_ids(company_id)
        # Les règles multi-sociétés lisent allowed_company_ids dans le contexte :
        # sans cette ligne, élargir le périmètre ne changerait rien aux requêtes.
        self = self.with_context(allowed_company_ids=company_ids)

        Employee = self.env["hr.employee"]
        today = fields.Date.context_today(self)
        erreurs = {}

        societes = [{"id": c.id, "name": c.name}
                    for c in self.env.user.company_ids.sorted("name")]
        total = Employee.search_count([("company_id", "in", company_ids)])

        # Lecture unique des contrats, partagée par trois blocs.
        rows = self._kd_section("contrats", lambda: self._kd_contract_rows(company_ids),
                                erreurs, None)

        comp = [("company_id", "in", company_ids)]

        def repartitions():
            dept = sorted(
                [{"label": d.name if d else "Sans département", "value": n}
                 for d, n in Employee._read_group(comp, ["department_id"], ["__count"])],
                key=lambda r: r["value"], reverse=True,
            )
            genre = []
            if "gender" in Employee._fields:  # supprimé en Odoo 19
                genre = [{"label": GENRE_FR.get(g, "Non renseigné"), "value": n}
                         for g, n in Employee._read_group(comp, ["gender"], ["__count"])]
            situation = []
            if "marital" in Employee._fields:
                situation = sorted(
                    [{"label": SITUATION_FR.get(m, m or "Non renseignée"), "value": n}
                     for m, n in Employee._read_group(comp, ["marital"], ["__count"])],
                    key=lambda r: r["value"], reverse=True)
            categorie = sorted(
                [{"label": c.name if c else "Sans catégorie", "value": n}
                 for c, n in Employee._read_group(comp, ["category_ids"], ["__count"])],
                key=lambda r: r["value"], reverse=True)[:12]
            societe = sorted(
                [{"label": c.name if c else "—", "value": n}
                 for c, n in Employee._read_group(comp, ["company_id"], ["__count"])],
                key=lambda r: r["value"], reverse=True)
            return {
                "by_department": attach_pct(dept),
                "by_gender": attach_pct(genre),
                "by_marital": attach_pct(situation),
                "by_category": attach_pct(categorie),
                "by_company": attach_pct(societe),
            }

        rep = self._kd_section("répartitions", repartitions, erreurs, {
            "by_department": [], "by_gender": [], "by_marital": [],
            "by_category": [], "by_company": [],
        })

        contrats = self._kd_contracts_vide()
        if rows is not None:
            contrats = self._kd_section(
                "alertes",
                lambda: self._kd_contracts(company_ids, today, horizon, rows),
                erreurs, contrats)
        elif "contrats" not in erreurs:
            erreurs["alertes"] = "Le module Contrats n'est pas disponible sur cette instance."

        mouvements = self._kd_section(
            "mouvements",
            lambda: self._kd_movements(company_ids, today, rows),
            erreurs, self._kd_movements_vide())

        conges = self._kd_leaves_vide()
        if "hr.leave" in self.env:
            conges = self._kd_section(
                "congés", lambda: self._kd_leaves(company_ids, today),
                erreurs, conges)

        qualite = self._kd_section(
            "qualité", lambda: self._kd_quality(company_ids, total, rows),
            erreurs, {"rows": [], "clean": True})

        # Les autres applications du groupe. Chaque section se protège
        # elle-même ; `erreurs` recueille ce qui a échoué pour l'afficher.
        applications = self._kd_section(
            "applications", lambda: self._kd_apps(company_ids, today, erreurs),
            erreurs, {"sections": []})

        presents = None
        if "hr.attendance" in self.env:
            presents = self._kd_section(
                "présences",
                lambda: self.env["hr.attendance"].search_count(
                    [("check_out", "=", False), ("employee_id.company_id", "in", company_ids)]),
                erreurs, None)

        kpis = {
            "total": total,
            "departments": len([d for d in rep["by_department"]
                                if d["label"] != "Sans département"]),
            "companies": len(rep["by_company"]),
            "overdue": contrats["kpis"]["overdue"],
            "due": contrats["kpis"]["due"],
            "hires_12m": mouvements["kpis"]["hires_12m"],
            "exits_12m": mouvements["kpis"]["exits_12m"],
            "pending_leaves": conges["kpis"]["pending"],
            "absent_today": conges["kpis"]["absent_today"],
        }
        if presents is not None:
            kpis["present_now"] = presents

        return {
            "meta": {
                "schema": 2,
                "today": fields.Date.to_string(today),
                "alert_days": horizon,
                "horizons": list(HORIZONS),
                "company_id": company_id or False,
                "companies": societes,
                "scope": len(company_ids),
                "errors": erreurs,
                "can_export": self.env.user.has_group("base.group_allow_export"),
                "can_see_sensitive": self.env.user.has_group("hr.group_hr_manager"),
            },
            "kpis": kpis,
            "distribution": rep,
            "contracts": contrats,
            "movements": mouvements,
            "leaves": conges,
            "quality": qualite,
            "apps": applications,
        }
