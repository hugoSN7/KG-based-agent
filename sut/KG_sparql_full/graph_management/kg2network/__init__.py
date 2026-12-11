"""kg2network: compile a knowledge-graph delta into native network commands.

    one graph                        ->   the whole network it describes  (render)
    faulty graph + resolved graph    ->   ANI update_config payload       (diff)

Two directions over one set of emitters. `render` walks every individual of a graph and
produces the complete configuration of every device in it; `diff` compares two graphs at
the granularity of an individual and `compile` turns only what moved into commands.
Because both dispatch to the same emitters, covering a new ontology class extends both,
and `changes_between` cross-checks one against the other.

`emitters/` map one ontology class each; `backends/` speak one platform each; anything
no emitter can express is reported rather than dropped.
"""
from .ani import ANIError, submit, validate
from .compile import compile_delta
from .context import GraphContext
from .diff import diff, load
from .model import ChangeKind, Command, Delta, Plan, Unrepresentable
from .render import changes_between, device_configurations, render

__all__ = [
    "ANIError", "submit", "validate",
    "compile_delta", "GraphContext", "diff", "load", "render",
    "device_configurations", "changes_between",
    "ChangeKind", "Command", "Delta", "Plan", "Unrepresentable",
]
