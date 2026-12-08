"""``mu2edaq-dotfiles-report``: the fleet report of the managed login environment (stream D, DESIGN C.2).

Pipeline::

    collect (ssh fan-out, --local, or --from-dir)  ->  raw target records  (collect.py, model.py)
    evaluate every record against the rules table  ->  issues per target   (rules.py)
    aggregate: domains, matrix, summary, --compare ->  the report document (aggregate.py)
    render: text, JSON (fleet-report/1), HTML      ->  stdout and --out DIR (render_*.py)

Collection always stages its own copy of ``mu2edaq-dotfiles status`` (``--source``, default this checkout) in the
payload, so every target answers with the same schema (``share/schema/status-v1.json``) and never-installed homes
work. Nothing is written on a target: the payload's temporary directory under ``/tmp`` is the only trace, and it
is removed when the session ends.

Every output passes through ``redact.py``: no Kerberos principal other than the group principals, and no
secret-looking value, ever reaches the JSON, text, HTML or raw files.
"""
