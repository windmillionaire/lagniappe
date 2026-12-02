from flask import Blueprint

automations = Blueprint("automations", __name__)

from . import main

__all__ = ["automations"]
