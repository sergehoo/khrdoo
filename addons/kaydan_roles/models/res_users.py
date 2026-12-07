# -*- coding: utf-8 -*-
"""Page d'accueil déduite du rôle métier.

Sans action d'accueil (``res.users.action_id``), Odoo dépose l'utilisateur sur
la première application de son menu — en pratique Discussion, qui n'apprend
rien à personne. Ce module fait atterrir chacun sur l'écran de son métier.

Deux points de vigilance guident l'implémentation :

* **L'ordre de priorité compte.** Les rôles Kaydan s'emboîtent par
  ``implied_ids`` : « Direction générale » possède aussi les groupes RH,
  commercial, finance et projet. Testé après eux, un directeur général serait
  classé dans le premier métier rencontré. La table est donc parcourue du plus
  englobant au plus spécifique, et la première correspondance gagne.
* **On ne teste que le niveau N de chaque métier.** « Directeur RH » implique
  « Responsable RH » qui implique « Assistant RH » : vérifier le niveau le plus
  bas attrape les trois niveaux en une seule entrée.

Le réglage n'écrase jamais un choix manuel : il ne remplit que les comptes
dont l'accueil est vide. Pour réimposer la règle partout, utiliser l'action
serveur « Kaydan : réappliquer les pages d'accueil » (Paramètres ▸ Technique ▸
Actions serveur), qui force la réécriture.
"""
import logging

from odoo import api, models
from odoo.exceptions import ValidationError

_logger = logging.getLogger(__name__)

# (groupe, action d'accueil) — du plus englobant au plus spécifique.
# Un métier dont l'action n'existe pas (module non installé) est simplement
# ignoré : la règle passe à l'entrée suivante.
ACCUEIL_PAR_ROLE = [
    # Direction : vue de pilotage du groupe. En premier, car « Direction
    # générale » hérite de tous les rôles métier.
    ("kaydan_roles.group_dir_generale", "kaydan_hr_dashboard.action_kaydan_hr_dashboard"),
    ("kaydan_roles.group_dir_assistant", "kaydan_hr_dashboard.action_kaydan_hr_dashboard"),
    # Ressources humaines — les trois niveaux, via le groupe N.
    ("kaydan_roles.group_rh_assistant", "kaydan_hr_dashboard.action_kaydan_hr_dashboard"),
    # Recrutement — « Postes » et non « Candidatures d'un poste » :
    # cette dernière exige un active_id et Odoo refuse de l'utiliser comme
    # page d'accueil (« requires a record to be selected beforehand »).
    ("kaydan_roles.group_rec_charge", "hr_recruitment.action_hr_job"),
    # Comptabilité et finance
    ("kaydan_roles.group_fin_assistant", "account.open_account_journal_dashboard_kanban"),
    # Commercial
    ("kaydan_roles.group_com_commercial", "crm.crm_lead_action_pipeline"),
    # Projets
    ("kaydan_roles.group_prj_membre", "project.open_view_project_all"),
    # Administrateur système : la console de configuration.
    ("base.group_system", "base_setup.action_general_configuration"),
]

# Employé sans rôle métier : ses propres congés, le seul écran qui le concerne.
ACCUEIL_PAR_DEFAUT = "hr_holidays.hr_leave_action_my"


class ResUsers(models.Model):
    _inherit = "res.users"

    def _kaydan_action_accueil(self):
        """Identifiant de l'action d'accueil correspondant au rôle, ou None."""
        self.ensure_one()
        donnees = self.env["ir.model.data"]
        for groupe, action in ACCUEIL_PAR_ROLE + [(None, ACCUEIL_PAR_DEFAUT)]:
            if groupe and not self.has_group(groupe):
                continue
            action_id = donnees._xmlid_to_res_id(action, raise_if_not_found=False)
            if action_id:
                return action_id
            if groupe:
                # Le module qui porte cette action n'est pas installé : on ne
                # bloque pas l'utilisateur, on essaie l'entrée suivante.
                _logger.debug("Accueil Kaydan : action %s introuvable, on continue.", action)
        return None

    def _kaydan_appliquer_accueil(self, forcer=False):
        """Pose l'action d'accueil. Ne touche pas aux choix manuels sauf si *forcer*."""
        for utilisateur in self:
            if utilisateur.action_id and not forcer:
                continue
            action_id = utilisateur._kaydan_action_accueil()
            if not action_id or action_id == utilisateur.action_id.id:
                continue
            try:
                # sudo : un responsable RH qui crée un utilisateur n'a pas
                # forcément le droit d'écrire sur ir.actions.
                utilisateur.sudo().write({"action_id": action_id})
            except ValidationError:
                # Odoo refuse comme page d'accueil toute action qui attend un
                # enregistrement sélectionné (active_id). Une entrée de table
                # mal choisie ne doit jamais empêcher de créer un compte :
                # on journalise et on laisse l'accueil vide.
                _logger.warning(
                    "Accueil Kaydan : l'action %s est refusée comme page "
                    "d'accueil pour %s ; corrigez ACCUEIL_PAR_ROLE.",
                    action_id, utilisateur.login)

    @api.model
    def _kaydan_appliquer_accueil_tous(self, forcer=False):
        """Point d'entrée pour l'action serveur et la ligne de commande."""
        utilisateurs = self.search([("share", "=", False)])
        utilisateurs._kaydan_appliquer_accueil(forcer=forcer)
        _logger.info("Accueil Kaydan : %s compte(s) traité(s) (forcer=%s).",
                     len(utilisateurs), forcer)
        return True

    @api.model_create_multi
    def create(self, vals_list):
        utilisateurs = super().create(vals_list)
        # Odoo ne recopie que les groupes du modèle d'utilisateur par défaut,
        # jamais l'action d'accueil : c'est ici que le nouveau compte la reçoit.
        utilisateurs.filtered(lambda u: not u.share)._kaydan_appliquer_accueil()
        return utilisateurs

    def write(self, vals):
        resultat = super().write(vals)
        # Un changement de rôle doit pouvoir déposer l'accueil d'un compte qui
        # n'en avait pas encore. On ne touche pas à ceux déjà réglés.
        if "groups_id" in vals:
            self.filtered(lambda u: not u.share and not u.action_id)._kaydan_appliquer_accueil()
        return resultat
