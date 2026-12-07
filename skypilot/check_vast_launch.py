"""Fail the image build if SkyPilot could rent a Vast.ai machine nobody asked for.

    python check_vast_launch.py

SkyPilot 0.14.3 quotes the values in its Vast.ai offer search. vastai-sdk from 1.0.0
drops every filter after the first quoted value, so the search returned machines of
any card in any region, and SkyPilot rented the first. patches/vast-offer-search.patch
fixes the search and refuses a machine that is not the one asked for. This check runs
the patched launch against the real SDK's query handling, with Vast.ai's API replaced
by a stand-in, and exits 1 if a filter is lost or the wrong machine is rented.
"""

import json
import sys

from sky.provision.vast import utils
from vastai.utils import preprocess_search_query

WANTED = {"id": 2, "gpu_name": "RTX 3060 Ti", "num_gpus": 1, "geolocation": "Ontario, CA, NA"}
WRONG_CARD = {"id": 1, "gpu_name": "RTX PRO 5000", "num_gpus": 1, "geolocation": "Ontario, CA, NA"}
WRONG_PLACE = {"id": 3, "gpu_name": "RTX 3060 Ti", "num_gpus": 1, "geolocation": "China, CN, AS"}


class FakeVast:
    """Stands in for Vast.ai's API; the query still goes through the real SDK's reader."""

    def __init__(self, offers):
        self.offers = offers
        self.sent_query = None
        self.rented = None
        self.client = type("Client", (), {"api_key": "not-a-key"})()

    def search_offers(self, query):
        _, _, self.sent_query = preprocess_search_query(query)
        return [dict(offer) for offer in self.offers]

    def create_instance(self, **params):
        self.rented = params["id"]
        return {"new_contract": 77}

    def show_instance(self, id):
        return {"id": id, "machine_id": 152558, "gpu_name": "RTX 3060 Ti", "image_runtype": "ssh"}


def launch(fake):
    utils.vast.vast = lambda: fake
    return utils.launch(
        name="cvr-test-head",
        instance_type="1x-RTX_3060_Ti-32-65536",
        region="Ontario, CA, NA",
        disk_size=256,
        image_name="vastai/base:0.0.2",
        ports=None,
        preemptible=False,
        secure_only=False,
    )


def main() -> int:
    failures = []
    written = []

    class Capture:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def write(self, text):
            written.append(text)

    utils.open = lambda *args, **kwargs: Capture()  # the container's log, captured

    # The filters reach Vast.ai, and the machine asked for is rented although a
    # wrong one is listed first.
    fake = FakeVast([WRONG_CARD, WRONG_PLACE, WANTED])
    launch(fake)
    for clause in (
        "geolocation in [CA,US]",
        "gpu_name = RTX_3060_Ti",
        "num_gpus = 1",
        "disk_space >= 256",
        "cpu_ram >= 64",
    ):
        if clause not in (fake.sent_query or ""):
            failures.append(f"the search lost its filter {clause!r}: sent {fake.sent_query!r}")
    if fake.rented != WANTED["id"]:
        failures.append(f"rented offer {fake.rented}, not the one asked for ({WANTED['id']})")

    # What was rented is recorded in the container's log.
    record = "".join(written)
    if not record.startswith("cvr vast machine: "):
        failures.append(f"no record of the rented machine was written: {record!r}")
    else:
        fields = json.loads(record.removeprefix("cvr vast machine: "))
        if fields.get("machine_id") != 152558 or fields.get("cluster") != "cvr-test-head":
            failures.append(f"the record of the rented machine is wrong: {fields!r}")
    if "not-a-key" in record:
        failures.append("the record of the rented machine contains the API key")

    # With only wrong machines on offer, nothing is rented.
    fake = FakeVast([WRONG_CARD, WRONG_PLACE])
    try:
        launch(fake)
        failures.append("launch succeeded with only wrong machines on offer")
    except RuntimeError:
        pass
    if fake.rented is not None:
        failures.append(f"rented offer {fake.rented} although no offer matched")

    for failure in failures:
        print(f"vast launch: {failure}", file=sys.stderr)
    if not failures:
        print("vast launch: ok")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
