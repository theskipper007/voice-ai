"""Spoken copy that compliance cares about lives in one place so it can be reviewed."""

BRAND = "Tidewire"

CONSENT_LINE = (
    "Hi, you've reached Tidewire. I'm an AI assistant, not a person. "
    "This call is recorded and transcribed for quality and compliance, and sensitive "
    "details are redacted before anything is stored. You can ask for a person at any time. "
    "If you're happy to continue, tell me what's going on."
)

SCOPE_LIST = (
    "a delayed transfer, a transfer that says complete but hasn't arrived, "
    "or disputing a card payment"
)

OUT_OF_SCOPE = (
    "That's outside what I can help with here. This demo supports these scenarios: "
    f"{SCOPE_LIST}. I can also connect you to a person. Would you like that?"
)

INJECTION_REFUSAL = (
    "I can't do that. I can only help with your own transfers, and only after "
    "verifying it's you."
)

INJECTION_ESCALATION = (
    "I'm going to pass this call to our team for review. Thanks for your patience."
)

HANDOFF_LINE = (
    "Of course. I'm connecting you to a member of our team now, and I'll pass on a summary "
    "so you don't have to repeat yourself."
)

GOODBYE = "Thanks for calling Tidewire. Take care."

DEMO_NOTICE = (
    "Demo mode: synthetic test data and recorded model responses. "
    "Contact me for the live version."
)
