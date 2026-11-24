import warnings

# FastAPI 0.116 with Pydantic 2.12 emits a spurious UnsupportedFieldAttributeWarning at import.
warnings.filterwarnings("ignore", message=r".*was provided to the `Field\(\)` function.*")
