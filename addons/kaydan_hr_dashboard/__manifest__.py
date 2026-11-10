# -*- coding: utf-8 -*-
{
    "name": "Kaydan ERP — Tableau de bord RH",
    # Le numéro de version DOIT être incrémenté à chaque livraison : sans cela
    # Odoo ne rejoue pas la mise à jour du module et l'on se retrouve avec du
    # Python neuf servi avec des assets JavaScript en cache — symptôme déjà
    # rencontré deux fois sur cette instance (écran blanc).
    "version": "18.0.1.1.0",
    "category": "Human Resources",
    "summary": "Tableau de bord RH : alertes de rupture de contrat, tendances "
               "d'effectif, congés, qualité du référentiel et exports",
    "description": """
Kaydan ERP — Tableau de bord Ressources Humaines
=================================================
Action cliente OWL regroupant le pilotage RH du groupe, sans aucune
bibliothèque JavaScript externe (graphes en CSS et SVG).

Alerte de rupture
-----------------
Horizon réglable (30 / 60 / 90 / 180 jours). Deux listes distinctes :
les contrats **à venir** et ceux **déjà dépassés mais toujours ouverts**,
qui exposent à une requalification. Charge par société, échéancier sur
douze mois, et « mur des échéances » exprimé en effectif : combien de
personnes restent sous contrat à la fin de chaque mois si rien n'est
renouvelé. Une tâche planifiée (désactivée par défaut) transforme
l'alerte en activités assignées aux responsables.

Tendances
---------
Entrées et sorties mois par mois sur deux ans, effectif reconstitué,
taux de rotation, ancienneté et pyramide des âges. Les dates d'embauche
proviennent des contrats (``min(date_start)``) et jamais de la date de
création de la fiche, qu'un import de masse rend inutilisable.

Congés
------
Jours pris par mois, par type et par département, file d'attente de
validation et son ancienneté, absents du jour et de la semaine. Les
calculs reposent sur les champs Date de la demande, pas sur les
datetime UTC, afin d'éviter tout décalage de fuseau.

Qualité du référentiel
----------------------
Employés sans contrat, sans responsable, sans numéro CNPS, sans date de
naissance : chaque anomalie est cliquable et ouvre la liste concernée.

Exports
-------
Cinq jeux (répertoire du personnel, échéances, mouvements, congés,
indicateurs) en XLSX ou en CSV point-virgule avec BOM, directement
ouvrable par Excel francophone. Catalogue fermé côté serveur, groupe
« Autoriser l'export » exigé, et données personnelles réservées aux
responsables RH.
""",
    "author": "Kaydan Groupe",
    "website": "https://kaydan.tech",
    "license": "LGPL-3",
    "depends": ["hr", "web", "mail"],
    "data": [
        "data/kaydan_dashboard_data.xml",
        "views/hr_dashboard_views.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "kaydan_hr_dashboard/static/src/scss/hr_dashboard.scss",
            "kaydan_hr_dashboard/static/src/js/hr_dashboard.js",
            "kaydan_hr_dashboard/static/src/xml/hr_dashboard.xml",
        ],
    },
    "installable": True,
    "application": False,
    "auto_install": False,
}
