"""`python -m school_desk` (from examples/school): the pretended mailboxes, and what is sent from them."""

import time

from school_desk.post import post_office

if __name__ == "__main__":
    with post_office().open(9143) as office:
        print(f"Mail to read at {office.imap}, to send at {office.smtp}, calendars at {office.caldav}")
        for address, account in office.accounts.items():
            print(f"  {address}  password: {account.password}")
        seen = 0
        while True:
            for _, people, mail in office.sent[seen:]:
                print(f"Sent to {', '.join(people)}: {mail['subject']}\n{mail.get_body(('plain',)).get_content()}")
            seen = len(office.sent)
            time.sleep(1)
