from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


@dataclass
class BotEvent:
    """
    Immutable message sent from the worker thread to the GUI via Queue.
    The GUI may only read; it must never write back through this channel.

    type values
    -----------
    "price"   : new tick price arrived
    "signal"  : strategy produced a signal
    "trade"   : a trade was opened or closed
    "pnl"     : updated PnL / position snapshot
    "log"     : human-readable activity message
    "status"  : status update (kill-switch, etc.)
    """

    type: str
    data: dict[str, Any] = field(default_factory=dict)
    timestamp: datetime = field(default_factory=datetime.now)
