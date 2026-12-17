"""Remove the Read / Write / Delete boxes of code nodes: their machines pick Flow files now.

`0324_flow_files_from_attachments` turned the boxes into the flows' Flow files and the
nodes' picks.
"""

from django.db import migrations

_BOXES = [
    (model_name, f"{slot}storage_grant_{grant}")
    for model_name, slots in (
        ("pythonnode", ("",)),
        ("webhooktriggernode", ("",)),
        ("classificationdecisiontablenode", ("pre_", "post_")),
    )
    for slot in slots
    for grant in ("read", "write", "delete")
]


class Migration(migrations.Migration):
    dependencies = [
        ("tables", "0324_flow_files_from_attachments"),
    ]

    operations = [
        migrations.RemoveField(model_name=model_name, name=name) for model_name, name in _BOXES
    ]
