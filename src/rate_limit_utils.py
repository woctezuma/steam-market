import time
from collections.abc import Callable

from src.market_types import RateLimits


class RateLimiter:
    def __init__(
        self,
        rate_limits: RateLimits,
        *,
        on_cooldown: Callable[[], None] | None = None,
    ) -> None:
        self.max_num_queries = rate_limits["max_num_queries"]
        self.cooldown = rate_limits["cooldown"]
        self.on_cooldown = on_cooldown
        self.query_count = 0

    def before_query(self) -> None:
        if self.query_count >= self.max_num_queries:
            if self.on_cooldown is not None:
                self.on_cooldown()

            print(
                f"Number of queries {self.query_count} reached. Cooldown: {self.cooldown} seconds",
            )
            time.sleep(self.cooldown)
            self.query_count = 0

        self.query_count += 1
