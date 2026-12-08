"""Offline environment check including a minimal HermiT invocation."""
import shutil
import rdflib, pyshacl, pydantic, yaml, httpx, openai, tiktoken, pandas, scipy, rapidfuzz
import owlready2 as owl

java = shutil.which("java")
if not java:
    raise SystemExit("Java not found in activated environment")
owl.JAVA_EXE = java
world = owl.World()
onto = world.get_ontology("https://example.org/environment-smoke#")
with onto:
    class Sample(owl.Thing):
        pass
owl.sync_reasoner(world, debug=0)
world.close()
print("Imports and minimal HermiT execution passed")
