# -*- coding: utf-8 -*-
"""Pose la page d'accueil sur les comptes existants lors de la montée en 1.1.0.

``post_init_hook`` ne s'exécute qu'à l'INSTALLATION du module. Sur une
instance où kaydan_roles est déjà installé — c'est le cas de la production —
seul un script de migration permet de traiter les comptes existants.

Le passage est doux : les comptes dont la page d'accueil a déjà été choisie
sont laissés tels quels. Pour réimposer la règle partout, lancer l'action
serveur « Kaydan : réappliquer les pages d'accueil ».
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return  # installation neuve : post_init_hook s'en charge
    env = api.Environment(cr, SUPERUSER_ID, {})
    env["res.users"]._kaydan_appliquer_accueil_tous(forcer=False)
    _logger.info("kaydan_roles 1.1.0 : pages d'accueil posées sur les comptes sans accueil.")
