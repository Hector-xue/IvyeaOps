"""Render fresh review candidates in a new directory. Never rewrite accepted baselines."""

from argparse import ArgumentParser
from pathlib import Path

from journeys import visual_candidate
from routes import ADS
from run import capture
from session import browser, goto, open_page


def collect(bundle, output):
    (output / "shots").mkdir(parents=True, exist_ok=False)
    with browser(bundle) as (engine, origin):
        for width, height in [(390, 844), (1440, 900)]:
            page = open_page(engine, origin, width, height)
            try:
                goto(page, origin, ADS)
                image, fonts = visual_candidate(page, output)
                print(width, image.name, fonts[0], flush=True)
                client = page.context.new_cdp_session(page)
                capture(page, client, output / "shots" / f"ads-{width}-zhumo-light.png")
                client.detach()
            finally:
                page.close()


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    collect(args.bundle, args.output)
