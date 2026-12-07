# -*- coding: utf-8 -*-
{
    "name": "Kaydan — Rôles métier (N / N+1 / N+2)",
    "summary": "Rôles utilisateurs prêts à l'emploi par métier et par niveau "
               "hiérarchique, et page d'accueil déduite du rôle.",
    # 1.1.0 : chaque utilisateur atterrit sur l'écran de son métier.
    "version": "18.0.1.1.0",
    "category": "Human Resources",
    "author": "Kaydan Groupe",
    "website": "https://kaydan.tech",
    "description": """
Rôles métier Kaydan
===================
Odoo ne livre que des groupes techniques par application (« Administrateur »,
« Utilisateur »…). Ce module ajoute des **rôles métier** correspondant à
l'organisation réelle : dans chaque métier, trois niveaux qui s'emboîtent.

  N    — opérationnel : travaille sur ses propres dossiers
  N+1  — encadrement  : voit et valide ceux de son équipe
  N+2  — direction    : administre l'ensemble du métier

Chaque niveau HÉRITE du précédent (implied_ids) : attribuer « Directeur RH »
accorde automatiquement tout ce que possèdent Responsable RH et Assistant RH.
Un rôle par métier apparaît comme une liste déroulante dans la fiche
utilisateur (Paramètres ▸ Utilisateurs & Sociétés ▸ Utilisateurs).

Aucun droit n'est inventé : les rôles ne font que combiner des groupes
standards Odoo déjà présents sur l'instance.

Page d'accueil par métier
-------------------------
Sans réglage, Odoo dépose chaque utilisateur sur la première application de
son menu — en pratique Discussion. Le rôle détermine désormais l'écran
d'arrivée :

  Direction, RH            Tableau de bord RH
  Recrutement              Candidatures
  Comptabilité et finance  Tableau de bord comptable
  Commercial               Pipeline CRM
  Projets                  Projets
  Administrateur système   Paramètres
  Employé sans rôle        Mes congés

Le réglage s'applique à la création du compte et à la mise à jour du module,
sans jamais écraser un choix fait à la main. L'action serveur « Kaydan :
réappliquer les pages d'accueil » force la règle partout.
""",
    "license": "LGPL-3",
    "depends": [
        "base_setup",
        "hr", "hr_holidays", "hr_recruitment", "hr_contract", "hr_attendance",
        "hr_expense", "sales_team", "crm", "account", "project", "survey",
        # L'accueil des rôles RH et Direction pointe sur son action.
        "kaydan_hr_dashboard",
    ],
    "data": [
        "security/kaydan_roles.xml",
        "data/kaydan_roles_actions.xml",
    ],
    "post_init_hook": "post_init_hook",
    "installable": True,
    "application": False,
    "auto_install": False,
}
