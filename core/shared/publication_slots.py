"""Regular delivery requirements used by scheduling and quota decisions."""

from core.config import ChannelRegistry

REGULAR_SLOTS = {
    cfg.slug: tuple(cfg.slots) for cfg in ChannelRegistry.load_all()
}
