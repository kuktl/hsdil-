import warnings

# FastAPI 0.116 + Pydantic 2.12 print a long, harmless "UnsupportedFieldAttributeWarning"
# at startup (a known version mismatch, not a problem in our code). Hidden to keep
# the terminal readable. Remove this when FastAPI is upgraded.
warnings.filterwarnings("ignore", message=r".*was provided to the `Field\(\)` function.*")
