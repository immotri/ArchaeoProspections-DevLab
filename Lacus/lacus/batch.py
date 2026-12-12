"""Per-import CRS reuse; never silently override conflicting embedded metadata."""
from dataclasses import replace
from .readers import inspect_source,validate_reference


def subsequent_options(first,path,project_crs):
    options=replace(first,override_embedded_crs=False)
    options.validate();meta=inspect_source(path,options);validate_reference(meta,options,project_crs)
    return options
