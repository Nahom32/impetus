"""LLM-based evaluation: real model behaviour where the simulation had scripts.

Three levels, all recorded and replayable:

1. the model as the interpreter of free-text inputs (``interpretation``);
2. the model as the world: tool results and the customer (``world``);
3. the model as the planner that does the work (``planner``).

Live calls go through ``cassette``: a run with ``record`` saves each reply, and
every later run replays them, so CI is free and deterministic and live calls
are made only on request.
"""
