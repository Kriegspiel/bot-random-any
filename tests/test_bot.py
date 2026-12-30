from __future__ import annotations

import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import call, patch

import bot


class BotTests(unittest.TestCase):
    def tearDown(self) -> None:
        bot.configure_runtime_paths()

    def test_lobby_profile_sync_retries_without_interrupting_active_games(self) -> None:
        with (
            patch.dict(os.environ, {"KRIEGSPIEL_SUPPORTED_RULE_VARIANTS": "dutch"}),
            patch.object(bot, "post_json", side_effect=[bot.requests.ConnectionError(), {}]) as post,
            patch.object(bot, "get_json", return_value={"games": []}),
            patch.object(bot, "maybe_create_lobby_game"),
            patch.object(bot, "maybe_join_bot_lobby_game"),
            patch.object(bot, "GameRunnerScheduler") as scheduler,
            patch.object(bot.time, "sleep", side_effect=[None, None, KeyboardInterrupt]),
            self.assertRaises(KeyboardInterrupt),
        ):
            bot.run_loop(2)

        sync = call("/bots/profile", {"follow_human_spectators": True, "supported_rule_variants": ["dutch"]})
        self.assertEqual(post.call_args_list, [sync, sync])
        self.assertEqual(scheduler.return_value.reconcile.call_count, 3)

    def test_runtime_paths_isolate_instance_env_and_state(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            temp_path = Path(temp_dir)
            env_path = temp_path / "randobotany.env"
            state_path = temp_path / "state" / "randobotany.json"
            env_path.write_text("KRIEGSPIEL_BOT_USERNAME=randobotany2\n", encoding="utf-8")

            with patch.dict(os.environ, {}, clear=True):
                bot.configure_runtime_paths(env_path=env_path, state_path=state_path)
                bot.load_env_file()
                bot.save_token("token-1")

                self.assertEqual(os.environ["KRIEGSPIEL_BOT_USERNAME"], "randobotany2")
                self.assertEqual(state_path.read_text(encoding="utf-8").count("token-1"), 1)

    def test_under_active_game_limit_caps_parallel_games_at_ten(self) -> None:
        self.assertTrue(bot.under_active_game_limit([{"state": "active"}] * 9))
        self.assertFalse(bot.under_active_game_limit([{"state": "active"}] * 10))

    def test_active_game_discovery_limit_parses_default_and_custom_env(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(bot.active_game_discovery_limit(), 100)
        with patch.dict(os.environ, {"KRIEGSPIEL_ACTIVE_GAME_DISCOVERY_LIMIT": "40"}):
            self.assertEqual(bot.active_game_discovery_limit(), 40)
        with patch.dict(os.environ, {"KRIEGSPIEL_ACTIVE_GAME_DISCOVERY_LIMIT": "0"}):
            self.assertEqual(bot.active_game_discovery_limit(), 1)
        with patch.dict(os.environ, {"KRIEGSPIEL_ACTIVE_GAME_DISCOVERY_LIMIT": "250"}):
            self.assertEqual(bot.active_game_discovery_limit(), 100)
        with patch.dict(os.environ, {"KRIEGSPIEL_ACTIVE_GAME_DISCOVERY_LIMIT": "invalid"}):
            self.assertEqual(bot.active_game_discovery_limit(), 100)

    def test_default_profile_accepts_dutch_games_and_respects_configured_list(self) -> None:
        game = {"game_code": "DUT123", "created_by": "randobot", "rule_variant": "dutch"}
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(bot.supported_rule_variants(), ["berkeley_any", "dutch"])
            self.assertEqual(bot.open_bot_lobby_candidates([game], profile_lookup=lambda _: {"role": "bot"}), [game])
            self.assertEqual(bot.create_payload()["rule_variant"], "berkeley_any")
        with patch.dict(os.environ, {"KRIEGSPIEL_SUPPORTED_RULE_VARIANTS": "berkeley,unknown,berkeley"}):
            self.assertEqual(bot.supported_rule_variants(), ["berkeley"])
            self.assertEqual(bot.open_bot_lobby_candidates([game]), [])

    def test_open_bot_lobby_candidates_only_include_other_bot_waiting_games(self) -> None:
        with patch.dict("os.environ", {"KRIEGSPIEL_BOT_USERNAME": "randobotany"}):
            candidates = bot.open_bot_lobby_candidates(
                [
                    {
                        "game_code": "BOT123",
                        "created_by": "gptnano",
                        "rule_variant": "berkeley_any",
                    },
                    {
                        "game_code": "SELF12",
                        "created_by": "randobotany",
                        "rule_variant": "berkeley_any",
                    },
                    {
                        "game_code": "HUM123",
                        "created_by": "fil",
                        "rule_variant": "berkeley_any",
                    },
                ],
                profile_lookup=lambda username: {"role": "bot" if username == "gptnano" else "user"},
            )

        self.assertEqual([game["game_code"] for game in candidates], ["BOT123"])

    def test_open_bot_lobby_candidates_only_include_supported_rule_variants(self) -> None:
        with patch.dict("os.environ", {"KRIEGSPIEL_BOT_USERNAME": "randobotany", "KRIEGSPIEL_SUPPORTED_RULE_VARIANTS": "berkeley_any"}):
            candidates = bot.open_bot_lobby_candidates(
                [
                    {"game_code": "BER123", "created_by": "gptnano", "rule_variant": "berkeley"},
                    {"game_code": "ANY123", "created_by": "gptnano", "rule_variant": "berkeley_any"},
                ],
                profile_lookup=lambda username: {"role": "bot"},
            )

        self.assertEqual([game["game_code"] for game in candidates], ["ANY123"])

    def test_choose_bot_game_to_join_returns_candidate(self) -> None:
        games = [{"game_code": "BOT123", "created_by": "gptnano", "rule_variant": "berkeley_any"}]

        with patch.dict("os.environ", {"KRIEGSPIEL_BOT_USERNAME": "randobotany"}):
            with patch.object(bot.random, "choice", side_effect=lambda items: items[0]):
                with patch.object(bot, "get_public_user", return_value={"role": "bot"}):
                    self.assertEqual(bot.choose_bot_game_to_join(games, rng=bot.random)["game_code"], "BOT123")

    def test_maybe_join_bot_lobby_game_records_attempt_even_when_probability_misses(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / ".bot-state.json"
            mine = {"games": []}
            open_games = {"games": [{"game_code": "BOT123", "created_by": "gptnano", "rule_variant": "berkeley_any"}]}

            def fake_get_json(path: str) -> dict:
                if path == "/game/mine/active":
                    return mine
                if path == "/game/open":
                    return open_games
                raise AssertionError(path)

            with patch.object(bot, "STATE_PATH", state_path):
                with patch.dict("os.environ", {"KRIEGSPIEL_BOT_USERNAME": "randobotany"}):
                    with patch.object(bot, "get_json", side_effect=fake_get_json):
                        with patch.object(bot, "get_public_user", return_value={"role": "bot"}):
                            with patch.object(bot.random, "choice", side_effect=lambda items: items[0]):
                                with patch.object(bot.random, "random", return_value=0.9):
                                    with patch.object(bot.time, "time", return_value=400.0):
                                        with patch.object(bot, "post_json") as post_mock:
                                            self.assertFalse(bot.maybe_join_bot_lobby_game(rng=bot.random))

                self.assertFalse(bot.can_attempt_bot_join(now=699.0))
                self.assertTrue(bot.can_attempt_bot_join(now=700.0))
                post_mock.assert_not_called()

    def test_maybe_join_bot_lobby_game_records_sample_even_without_candidate(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / ".bot-state.json"

            def fake_get_json(path: str) -> dict:
                if path == "/game/mine/active":
                    return {"games": []}
                if path == "/game/open":
                    return {"games": []}
                raise AssertionError(path)

            with patch.object(bot, "STATE_PATH", state_path):
                with patch.object(bot, "get_json", side_effect=fake_get_json):
                    with patch.object(bot.time, "time", return_value=400.0):
                        with patch.object(bot, "post_json") as post_mock:
                            self.assertFalse(bot.maybe_join_bot_lobby_game())

                self.assertFalse(bot.can_attempt_bot_join(now=699.0))
                self.assertTrue(bot.can_attempt_bot_join(now=700.0))
                post_mock.assert_not_called()

    def test_maybe_join_bot_lobby_game_skips_open_sample_during_cooldown(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / ".bot-state.json"
            calls: list[str] = []

            def fake_get_json(path: str) -> dict:
                calls.append(path)
                raise AssertionError(path)

            with patch.object(bot, "STATE_PATH", state_path):
                bot.record_bot_join_attempt(now=100.0)
                with patch.object(bot, "get_json", side_effect=fake_get_json):
                    with patch.object(bot.time, "time", return_value=130.0):
                        self.assertFalse(bot.maybe_join_bot_lobby_game())

            self.assertEqual(calls, [])

    def test_can_attempt_bot_join_uses_local_cooldown_state(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / ".bot-state.json"
            with patch.object(bot, "STATE_PATH", state_path):
                bot.record_bot_join_attempt(now=100.0)
                self.assertFalse(bot.can_attempt_bot_join(now=399.0))
                self.assertTrue(bot.can_attempt_bot_join(now=400.0))

    def test_has_own_waiting_game_detects_existing_lobby(self) -> None:
        with patch.dict("os.environ", {"KRIEGSPIEL_BOT_USERNAME": "randobot"}):
            self.assertTrue(bot.has_own_waiting_game([{"game_code": "ABC123", "created_by": "randobot"}]))
            self.assertFalse(bot.has_own_waiting_game([{"game_code": "XYZ789", "created_by": "gptnano"}]))

    def test_maybe_play_game_asks_any_before_random_move(self) -> None:
        states = [
            {
                "state": "active",
                "turn": "white",
                "your_color": "white",
                "possible_actions": ["move", "ask_any"],
                "allowed_moves": ["e2e4", "d2d4"],
            },
            {
                "state": "active",
                "turn": "white",
                "your_color": "white",
                "possible_actions": ["move"],
                "allowed_moves": ["d2d4"],
            },
        ]
        posts: list[tuple[str, dict | None]] = []

        def fake_get_json(path: str) -> dict:
            self.assertEqual(path, "/game/game-1/state")
            return states.pop(0)

        def fake_post_json(path: str, payload: dict | None = None) -> dict:
            posts.append((path, payload))
            if path.endswith("/ask-any"):
                return {"announcement": "No pawn captures."}
            return {"announcement": "Move complete", "move_done": True}

        with patch.object(bot, "get_json", side_effect=fake_get_json):
            with patch.object(bot, "post_json", side_effect=fake_post_json):
                self.assertTrue(bot.maybe_play_game("game-1"))

        self.assertEqual(
            posts,
            [
                ("/game/game-1/ask-any", None),
                ("/game/game-1/move", {"uci": "d2d4"}),
            ],
        )

    def test_dutch_asks_only_on_a_turn_with_an_explicit_can_i_action(self) -> None:
        def turn(move, actions):
            return {
                "state": "active", "turn": "white", "your_color": "white",
                "allowed_moves": [move], "possible_actions": actions,
            }

        states = [
            turn("e2e4", ["move"]),           # Opening, before the first notice.
            turn("g1f3", ["move"]),           # The automatic yes already counts.
            turn("e4d5", ["move", "ask_any"]),
            turn("f1e2", ["move"]),           # Yes still permits a piece move.
            turn("h2h3", ["move"]),           # Retry in the same turn.
        ]
        done = {"announcement": "MOVE_DONE", "move_done": True}
        replies = [done, done, {"announcement": "HAS_ANY"}, {"announcement": "ILLEGAL_MOVE"}, done]
        with (
            patch.object(bot, "get_json", side_effect=states),
            patch.object(bot, "post_json", side_effect=replies) as post,
        ):
            self.assertTrue(bot.maybe_play_game("game-1"))
            self.assertTrue(bot.maybe_play_game("game-1"))
            self.assertFalse(bot.maybe_play_game("game-1"))
            self.assertTrue(bot.maybe_play_game("game-1"))
        self.assertEqual(post.call_args_list, [
            call("/game/game-1/move", {"uci": "e2e4"}),
            call("/game/game-1/move", {"uci": "g1f3"}),
            call("/game/game-1/ask-any"),
            call("/game/game-1/move", {"uci": "f1e2"}),
            call("/game/game-1/move", {"uci": "h2h3"}),
        ])

    def test_maybe_play_game_retries_moves_with_delay_until_one_succeeds(self) -> None:
        state = {
            "state": "active",
            "turn": "white",
            "your_color": "white",
            "possible_actions": ["move"],
            "allowed_moves": ["e2e4", "d2d4", "g1f3"],
        }
        posts: list[tuple[str, dict | None]] = []
        results = [
            {"announcement": "Illegal move", "move_done": False},
            {"announcement": "Move complete", "move_done": True},
        ]

        def fake_post_json(path: str, payload: dict | None = None) -> dict:
            posts.append((path, payload))
            return results.pop(0)

        with patch.object(bot, "get_json", return_value=state):
            with patch.object(bot, "choose_random_moves", return_value=["d2d4", "e2e4", "g1f3"]):
                with patch.object(bot, "post_json", side_effect=fake_post_json):
                    with patch.object(bot.time, "sleep") as sleep_mock:
                        self.assertTrue(bot.maybe_play_game("game-1"))

        self.assertEqual(
            posts,
            [
                ("/game/game-1/move", {"uci": "d2d4"}),
                ("/game/game-1/move", {"uci": "e2e4"}),
            ],
        )
        sleep_mock.assert_called_once_with(bot.FAILED_MOVE_RETRY_DELAY_SECONDS)

    @patch.object(bot, "post_json")
    def test_runner_scheduler_starts_one_runner_per_game_without_duplicates(self, post) -> None:
        class FakeRunner:
            def __init__(self, game_id: str) -> None:
                self.game_id = game_id
                self.started = 0
                self.stopped = 0
                self.joined = 0
                self.alive = False

            def start(self) -> None:
                self.started += 1
                self.alive = True

            def stop(self) -> None:
                self.stopped += 1
                self.alive = False

            def join(self, timeout: float | None = None) -> None:  # noqa: ARG002
                self.joined += 1

            def is_alive(self) -> bool:
                return self.alive

        created: dict[str, FakeRunner] = {}

        def runner_factory(game_id: str) -> FakeRunner:
            runner = FakeRunner(game_id)
            created[game_id] = runner
            return runner

        scheduler = bot.GameRunnerScheduler(poll_seconds=0.01, runner_factory=runner_factory)
        games = [
            {"state": "active", "game_id": "g1"},
            {"state": "active", "game_id": "g2"},
            {"state": "waiting", "game_id": "w1"},
        ]

        scheduler.reconcile(games)
        scheduler.reconcile(games)

        self.assertEqual(set(created), {"g1", "g2"})
        self.assertEqual(created["g1"].started, 1)
        self.assertEqual(created["g2"].started, 1)

        scheduler.reconcile([{"state": "active", "game_id": "g2"}])

        self.assertEqual(created["g1"].stopped, 0)
        self.assertIn("g1", scheduler.runners)
        self.assertIn("g2", scheduler.runners)

        created["g1"].alive = False
        scheduler.reconcile([{"state": "active", "game_id": "g2"}])

        self.assertNotIn("g1", scheduler.runners)
        self.assertIn("g2", scheduler.runners)
        self.assertEqual(post.call_args_list, [
            call("/game/g1/spectators", {"mode": "public"}, timeout=2),
            call("/game/g2/spectators", {"mode": "public"}, timeout=2),
        ])
        self.assertEqual(scheduler.spectators_synced, {"g2"})

    def test_public_spectators_retry_only_failed_games_after_starting_play(self) -> None:
        with patch.object(bot, "GameRunner") as runner, patch.object(bot, "post_json") as post:
            scheduler = bot.GameRunnerScheduler(poll_seconds=2)
            games = [
                {"state": "active", "game_id": "g1"},
                {"state": "active", "game_id": "g2"},
                {"state": "completed", "game_id": "done"},
            ]

            def send(path, payload, *, timeout):
                self.assertEqual(runner.return_value.start.call_count, 2)
                if post.call_count == 1:
                    raise bot.requests.Timeout()
                return {"effective": "off"}

            post.side_effect = send
            scheduler.reconcile(games)
            self.assertEqual(scheduler.spectators_synced, {"g2"})
            scheduler.reconcile(games)
            scheduler.reconcile(games)
            scheduler.reconcile([])

        first = call("/game/g1/spectators", {"mode": "public"}, timeout=2)
        second = call("/game/g2/spectators", {"mode": "public"}, timeout=2)
        self.assertEqual(post.call_args_list, [first, second, first])
        self.assertFalse(scheduler.spectators_synced)

    def test_one_slow_game_runner_does_not_block_another_runner(self) -> None:
        slow_started = threading.Event()
        release_slow = threading.Event()
        fast_played = threading.Event()

        def fake_get_json(path: str) -> dict[str, str]:
            game_id = path.split("/")[2]
            return {"state": "active", "turn": "white", "your_color": "white", "game_id": game_id}

        def fake_maybe_play_game(game_id: str) -> bool:
            if game_id == "slow":
                slow_started.set()
                release_slow.wait(timeout=1)
                return True
            fast_played.set()
            return True

        slow_runner = bot.GameRunner("slow", poll_seconds=0.01)
        fast_runner = bot.GameRunner("fast", poll_seconds=0.01)

        with patch.object(bot, "get_json", side_effect=fake_get_json):
            with patch.object(bot, "maybe_play_game", side_effect=fake_maybe_play_game):
                slow_runner.start()
                self.assertTrue(slow_started.wait(timeout=0.5))
                fast_runner.start()
                self.assertTrue(fast_played.wait(timeout=0.5))
                slow_runner.stop()
                fast_runner.stop()
                release_slow.set()
                slow_runner.join(timeout=1)
                fast_runner.join(timeout=1)

        self.assertFalse(slow_runner.is_alive())
        self.assertFalse(fast_runner.is_alive())


if __name__ == "__main__":
    unittest.main()
