import json
from pathlib import Path

from src.http_utils import http_get, update_cookie_from_response
from src.personal_info import get_cookie_dict
from src.utils import get_badge_creation_file_name

BOOSTER_CREATOR_URL = "https://steamcommunity.com/tradingcards/boostercreator/"
INIT_MARKER = "CBoosterCreatorPage.Init"


def get_booster_creator_url() -> str:
    return BOOSTER_CREATOR_URL


def extract_booster_packs_javascript(html_doc: str) -> str:
    marker_position = html_doc.find(INIT_MARKER)

    if marker_position == -1:
        error_message = (
            f"Could not find {INIT_MARKER} in the Booster Pack Creator page."
        )
        raise ValueError(error_message)

    array_start = html_doc.find("[", marker_position)

    if array_start == -1:
        error_message = f"Could not find the booster pack list after {INIT_MARKER}."
        raise ValueError(error_message)

    packs, _end_position = json.JSONDecoder().raw_decode(html_doc[array_start:])

    return json.dumps(packs, separators=(",", ":"))


def get_header_lines(file_name: str) -> list[str]:
    path = Path(file_name)

    if path.exists():
        with path.open(encoding="utf-8") as f:
            header_lines = [line.strip() for line in f if line.startswith("#")]

        if header_lines:
            return header_lines

    return [f"# Reference: {BOOSTER_CREATOR_URL}"]


def update_booster_game_creator_file(
    html_doc: str,
    file_name: str | None = None,
) -> int:
    if file_name is None:
        file_name = get_badge_creation_file_name(from_javascript=True)

    badges_as_str = extract_booster_packs_javascript(html_doc)
    header_lines = get_header_lines(file_name)

    with Path(file_name).open("w", encoding="utf-8") as f:
        for line in header_lines:
            print(line, file=f)

        print(badges_as_str, file=f)

    num_packs = len(json.loads(badges_as_str))

    print(f"Written {num_packs} booster packs to {file_name}.")

    return num_packs


def download_booster_creator_page() -> str:
    cookie = get_cookie_dict()

    resp_data = http_get(get_booster_creator_url(), cookie=cookie)
    update_cookie_from_response(cookie, resp_data)

    resp_data.raise_for_status()

    return str(resp_data.text)


def main() -> bool:
    html_doc = download_booster_creator_page()

    update_booster_game_creator_file(html_doc)

    return True


if __name__ == "__main__":
    main()
