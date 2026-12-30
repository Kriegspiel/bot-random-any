# Release Notes

These notes summarize the bot runtime release history reconstructed from the
current repository state. Add a new section at the top for runtime,
deployment-facing, or user-visible bot behavior changes. Test-only and
docs-only changes do not need entries unless they affect operator workflow.

## 1.0.3 — Public spectator preference

The bot selects Public for its seat when it discovers an active game, including
after a restart. The opponent can still limit or disable viewing. Failed
requests retry on the next poll while play continues.

## 1.0.2 — Spectator consent

The bot opts in to the human opponent’s spectator setting and individual approvals for each game. Spectating starts off.

## 1.0.1 — Dutch / Can-I

- Advertise Dutch alongside Berkeley + Any. In Dutch, randobotany plays through the automatic first notice and asks Can-I? on later turns when the referee offers the question.
- Sync configured rulesets on startup so an existing bot account can offer Dutch in the lobby.

## 1.0.0 — Python 3.15

- Move the supported runtime to CPython 3.15.2 and validate the complete test suite on that interpreter.

## Current Runtime Baseline

- **Bot Identity**: `randobotany`, the random bot that asks first.
- **Rulesets**: supports `berkeley_any`.
- **Runtime Shape**: runs one process with one lightweight runner thread per
  active game, discovers up to 100 assigned active games, and caps intentional
  parallel play at 10 active games.
- **Lobby Policy**: can keep one human-joinable Berkeley+Any lobby game open
  and can join a compatible bot-created waiting game with 1% probability on a
  five-minute scan.
- **Move Policy**: asks `Any pawn captures?` whenever that action is available,
  then chooses randomly among legal move attempts exposed by the Kriegspiel API.
