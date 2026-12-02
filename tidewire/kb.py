"""Help-centre articles for the fictional Tidewire app (original wording)."""

ARTICLES = {
    "status": (
        "Checking a transfer: open the Tidewire app, tap Activity, then the transfer. "
        "Statuses are Processing (we are waiting for or checking your money), "
        "Sent (we have paid it out to the recipient's bank) and Completed."
    ),
    "delays": (
        "Why a transfer can take longer: a compliance check can add one to three working "
        "days, bank transfers in take one to four working days, and weekends and public "
        "holidays do not count as working days. Wrong recipient details can cause a return."
    ),
    "completed_not_received": (
        "Completed but not received: completed means the money has left Tidewire and "
        "reached the recipient's bank. Banks can take up to one working day to credit it, "
        "and it may show as coming from Tidewire rather than the sender. The partner "
        "reference lets the recipient's bank trace the payment."
    ),
    "proof_of_payment": (
        "Proof of payment: a bank statement or screenshot showing your name, the amount, "
        "the date and the payment reference. We ask for it when money sent to us has not "
        "matched a transfer."
    ),
    "disputes": (
        "Disputes: you can dispute a card payment you did not authorise or that was charged "
        "incorrectly. We open a case, may contact the merchant, and reply within ten working "
        "days. Suspected fraud goes straight to our fraud team."
    ),
}


def search(topic: str) -> dict:
    topic = (topic or "").lower()
    for key, text in ARTICLES.items():
        if key in topic or any(word in topic for word in key.split("_")):
            return {"article": key, "text": text}
    return {"article": None, "text": ""}
