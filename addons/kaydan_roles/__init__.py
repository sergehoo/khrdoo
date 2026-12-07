# -*- coding: utf-8 -*-
from . import models


def post_init_hook(env):
    """Pose l'accueil sur les comptes existants qui n'en ont pas.

    Appelé à l'installation ET à chaque mise à jour du module. Les comptes
    dont la page d'accueil a été réglée à la main ne sont pas touchés : pour
    les réimposer, lancer l'action serveur « Kaydan : réappliquer les pages
    d'accueil ».
    """
    env["res.users"]._kaydan_appliquer_accueil_tous(forcer=False)
