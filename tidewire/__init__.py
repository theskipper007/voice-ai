"""Tidewire Voice: a multi-agent voice support agent for a fictional money-transfer app.

Everything in this package is provider-agnostic and runs offline. Model, STT and TTS
calls go through the interfaces in ``tidewire.providers``; the default provider serves
scripted responses over the synthetic accounts in ``tidewire.data``.
"""

BRAND = "Tidewire"
PRODUCT = "Tidewire Voice"
