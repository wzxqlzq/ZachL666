"""Gateways shipped by the A-share turtle application."""

from .email import EmailAlertGateway
from .market import AshareMarketGateway

__all__ = ["AshareMarketGateway", "EmailAlertGateway"]
