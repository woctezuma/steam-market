import inspect
import unittest
from unittest import mock

import market_arbitrage
import market_arbitrage_with_foil_cards
import market_buzz_detector
import market_gamble_detector


class TestCommandLineDefaults(unittest.TestCase):
    @staticmethod
    def test_function_and_cli_defaults_match() -> None:
        workflows = (
            (market_arbitrage, market_arbitrage.apply_workflow),
            (
                market_arbitrage_with_foil_cards,
                market_arbitrage_with_foil_cards.apply_workflow_for_foil_cards,
            ),
            (market_buzz_detector, market_buzz_detector.apply_workflow),
            (market_gamble_detector, market_gamble_detector.apply_workflow),
        )

        for module, function in workflows:
            signature = inspect.signature(function)
            cli_defaults = vars(module.build_argument_parser().parse_args([]))
            for name, value in cli_defaults.items():
                assert signature.parameters[name].default == value, (
                    f"{module.__name__}.{name}"
                )

    @staticmethod
    def test_main_uses_argument_parser() -> None:
        workflows = (
            (market_arbitrage, "apply_workflow"),
            (market_arbitrage_with_foil_cards, "apply_workflow_for_foil_cards"),
            (market_buzz_detector, "apply_workflow"),
            (market_gamble_detector, "apply_workflow"),
        )

        for module, function_name in workflows:
            with mock.patch.object(
                module,
                function_name,
                return_value=True,
            ) as apply_mock:
                module.main([])

            apply_mock.assert_called_once()
