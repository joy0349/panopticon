"""Which mailbox a message belongs to. The Gmail accounts are linked into Proton, so most new Gmail
mail is only ever seen there: it is told apart by its addresses. Pure code."""


def of(message: dict, accounts: list[str]) -> str:
    """The Gmail account it was read from or addressed to or sent from, else "proton"."""
    if message.get("account"):  # a Google export says whose it is
        return message["account"]
    named = [str(a).lower() for a in [*(message.get("to_addrs") or []), *(message.get("cc_addrs") or []),
                                      message.get("from_addr") or ""]]
    for account in accounts:
        if any(account.lower() in n for n in named):
            return account
    return "proton"


def label(messages: list[dict], accounts: list[str]) -> list[dict]:
    """Adds "mailbox" and drops the address lists, which the day listing does not need."""
    out = []
    for m in messages:
        out.append({**{k: v for k, v in m.items() if k not in ("to_addrs", "cc_addrs", "account")},
                    "mailbox": of(m, accounts)})
    return out
