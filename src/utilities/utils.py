import random


def randomize_members(members):
    if len(members) < 2 or len(set(members)) != len(members):
        raise ValueError("A draw requires at least two distinct participants")

    recipients = list(members)
    while True:
        random.shuffle(recipients)
        if all(giver != recipient for giver, recipient in zip(members, recipients)):
            return dict(zip(members, recipients))
