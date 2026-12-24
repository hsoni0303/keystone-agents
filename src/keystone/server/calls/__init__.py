"""Live calls over HTTP and a WebSocket, for a client with a microphone and a loudspeaker:

- `POST /calls` (`keystone.server.calls.desk.Asked`), signed in like for any other route: a ticket for one call, how
  long it holds, the chat the call is in, and the address and the form of sound to connect with;
- the WebSocket `/calls/line`. The client's first message is `{"type": "start", "ticket"}`; the ticket stands there and
  not in the address, which logs keep. Then it sends what the microphone hears, as binary messages, all the time, and
  `{"type": "hush"}` or `{"type": "end"}` when they press such a button.

What comes back is sound to play, binary, and what goes on, as JSON in text with a `type`:

- `ready`: `thread_id`, `agent`, `language`, `plays` (samples a second of the sound that comes);
- `state`: `listening`, `hearing` (they speak), `thinking` (agents work), `speaking`;
- `heard`: `text`, what they said so far, and `final` once they are done;
- `saying`: a sentence whose sound comes next: `kind` (`line`: said by the call itself, `answer`, `question`), `text`,
  `after` (of the first one: seconds since they were done speaking);
- `said`: it is over: `kind`, `text` as far as it was heard, `whole`;
- `hush`: throw away the sound that was not played yet;
- `answer`: the whole checked answer, `text`, and whether there is `more` in it than is read aloud;
- `waits`: the chat waits for them: `id`, `action`, `by_voice` (else it is to be answered on the screen);
- `error`: `code`, `reason`, `fix`; the call goes on;
- `ended`: `why` (`Calls.take`), then the socket is closed. It is closed with 1008 where a ticket is not valid.

What agents do meanwhile is in the chat's own event stream."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import Depends, FastAPI
from starlette.websockets import WebSocket

from keystone.core.errors import KeystoneError
from keystone.core.principal import Principal
from keystone.server.auth import from_here
from keystone.server.calls.desk import Asked, Calls, NoTicketError
from keystone.server.calls.line import REFUSED, OverError, SocketLine
from keystone.server.capabilities import CALLS, requires
from keystone.server.reaching import Reach
from keystone.server.run import log
from keystone.server.starting import Starts
from keystone.voice.calls.activity import RATE

Person = Annotated[Principal, Depends(requires(CALLS))]
PATH = "/calls/line"
FORM = "pcm_s16le"

__all__ = ["Asked", "Calls", "NoTicketError", "SocketLine", "call_routes"]


def call_routes(app: FastAPI, starts: Starts, reach: Reach) -> Calls:
    calls = Calls(app, starts, reach)

    @app.post("/calls")
    async def begin(person: Person, asked: Asked | None = None) -> dict[str, Any]:
        ticket, asked = await calls.ticket(person, asked or Asked())
        return {"ticket": ticket, "holds_seconds": calls.config.ticket_seconds, "path": PATH,
                "thread_id": asked.thread_id, "agent": asked.agent,
                "sends": {"format": FORM, "rate": RATE, "channels": 1},
                "plays": {"format": FORM, "rate": calls.voice.tts.rate, "channels": 1}}

    @app.websocket(PATH)
    async def talk(ws: WebSocket) -> None:
        if not from_here(ws, app.state.config.cors_origins):
            log.warning("a call from a page of another origin was refused")
            await ws.close(REFUSED)
            return
        await ws.accept()
        line = SocketLine(ws)
        try:
            await calls.take(await line.ticket(), line)
        except OverError as exc:
            line.code = exc.code
        except NoTicketError as exc:
            line.code = REFUSED
            await line.show("error", code=exc.code, reason=exc.message, fix=exc.fix)
        except KeystoneError as exc:
            log.warning("a call could not begin: %s", exc)
            await line.show("error", code=exc.code, reason=exc.message, fix=exc.fix)
        finally:
            await line.close()

    return calls
