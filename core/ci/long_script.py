"""Independent morning long preparation after the daily Shorts checkpoint."""
import os

from core.ci.dispatch import prepare_long_script


if __name__ == "__main__":
    prepare_long_script(os.environ["AI_CHANNEL"])
