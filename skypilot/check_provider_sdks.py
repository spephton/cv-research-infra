"""Fail the image build if a provider's SDK is missing from the image.

    python check_provider_sdks.py runpod vast lambda ...

SkyPilot names the packages each provider needs as an "extra" of its own package.
A provider whose packages are absent is reported as disabled when a job launches,
long after the image was built. This check moves that failure to build time: it
reads SkyPilot's own list for each named provider and exits 1 if any package is
absent or at a version SkyPilot does not accept.
"""

import importlib.metadata as metadata
import sys

from packaging.requirements import Requirement


def problems(provider: str) -> list[str]:
    """What stops `provider` from working in this environment; empty if nothing does."""
    skypilot = metadata.distribution("skypilot")
    if provider not in (skypilot.metadata.get_all("Provides-Extra") or []):
        return [f"SkyPilot {skypilot.version} has no provider called {provider!r}"]
    found = []
    for line in skypilot.requires or []:
        requirement = Requirement(line)
        # Extras' requirements carry a marker naming the extra; the rest are SkyPilot's own.
        if requirement.marker is None or "extra" not in str(requirement.marker):
            continue
        if not requirement.marker.evaluate({"extra": provider}):
            continue
        try:
            installed = metadata.version(requirement.name)
        except metadata.PackageNotFoundError:
            found.append(f"{requirement.name} is not installed")
            continue
        if not requirement.specifier.contains(installed, prereleases=True):
            found.append(
                f"{requirement.name} is {installed}, SkyPilot wants {requirement.specifier}"
            )
    return found


def main(providers: list[str]) -> int:
    if not providers:
        print("usage: check_provider_sdks.py PROVIDER...", file=sys.stderr)
        return 2
    failed = False
    for provider in providers:
        found = problems(provider)
        if found:
            failed = True
            print(f"{provider}: {'; '.join(found)}", file=sys.stderr)
        else:
            print(f"{provider}: ok")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
