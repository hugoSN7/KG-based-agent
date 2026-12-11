"""Package marker: gives this suite a unique module path.

Two SUTs carry test files with the same basenames (the scripted SUT vendors the
other's kg2network suite verbatim). Under pytest's default prepend import mode a
bare test file claims its basename as a top-level module, so the second one to be
collected errors out; as packages, each resolves under its own SUT's path instead.
"""
