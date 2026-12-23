from django.db import IntegrityError, transaction
from rbac.scoping.fields import (
    OrgScopedPrimaryKeyRelatedField,
    resolve_active_org_id,
)
from rest_framework import serializers
from tables.models.label_models import MAX_LABEL_DEPTH, Label


class LabelSerializer(serializers.ModelSerializer):
    full_path = serializers.SerializerMethodField()
    built_in = serializers.ReadOnlyField()
    # A label may only be parented under another label in the active org.
    parent = OrgScopedPrimaryKeyRelatedField(
        queryset=Label.objects.all(), required=False, allow_null=True
    )

    class Meta:
        model = Label
        fields = ["id", "name", "parent", "created_at", "metadata", "full_path", "built_in"]
        read_only_fields = ["id", "created_at", "full_path", "built_in"]
        extra_kwargs = {
            "name": {"validators": []},
        }

    def get_full_path(self, obj):
        full_paths = self.context.get("full_paths")
        if full_paths is not None and obj.id in full_paths:
            return full_paths[obj.id]
        return obj.full_path

    def _validate_parent_position(self, parent):
        """Reject a `parent` that would create a loop or a tree deeper than `MAX_LABEL_DEPTH`.

        Walks up from `parent` for at most `MAX_LABEL_DEPTH` levels, one query each, and
        stops at a level it has seen, so a loop already stored in the data can't hang it.
        """
        self_pk = self.instance.pk if self.instance is not None else None
        if parent.pk == self_pk:
            raise serializers.ValidationError({"parent": "A label cannot be its own parent."})

        levels_above = [parent.pk]
        current_id = parent.parent_id
        while (
            current_id is not None
            and current_id not in levels_above
            and len(levels_above) < MAX_LABEL_DEPTH
        ):
            if current_id == self_pk:
                raise serializers.ValidationError(
                    {
                        "parent": "This parent is a descendant of the label being "
                        "updated — assigning it would create a parent loop."
                    }
                )
            levels_above.append(current_id)
            current_id = (
                Label.objects.filter(pk=current_id).values_list("parent_id", flat=True).first()
            )

        if len(levels_above) + self._subtree_depth() > MAX_LABEL_DEPTH:
            raise serializers.ValidationError(
                {"parent": f"Labels can be nested at most {MAX_LABEL_DEPTH} levels deep."}
            )

    def _subtree_depth(self) -> int:
        """Levels of the label being saved and its descendants, counted up to `MAX_LABEL_DEPTH`."""
        if self.instance is None:
            return 1
        depth = 1
        level_ids = [self.instance.pk]
        while depth < MAX_LABEL_DEPTH:
            level_ids = list(
                Label.objects.filter(parent_id__in=level_ids).values_list("pk", flat=True)
            )
            if not level_ids:
                break
            depth += 1
        return depth

    def save(self, **kwargs):
        """Save the label; a name taken by a concurrent request since `validate` is a 400 too."""
        try:
            with transaction.atomic():
                return super().save(**kwargs)
        except IntegrityError as error:
            raise serializers.ValidationError(
                {"name": "Label with this name already exists."}
            ) from error

    def validate(self, attrs):
        view = self.context.get("view")
        scope = getattr(view, "label_scope", None)
        if scope is None and self.instance is not None:
            scope = self.instance.scope

        current_parent = self.instance.parent if self.instance is not None else None
        parent = attrs.get("parent", current_parent)
        if "parent" in attrs and parent is not None:
            if parent.scope != scope:
                raise serializers.ValidationError(
                    {"parent": "Parent label must belong to the same label tree (scope)."}
                )
            # An unchanged parent is not checked: a label already too deep can still be
            # renamed with a PUT.
            if parent != current_parent:
                self._validate_parent_position(parent)

        if "name" not in attrs and "parent" not in attrs:
            return attrs
        current_name = self.instance.name if self.instance is not None else None
        name = attrs.get("name", current_name)

        org_id = resolve_active_org_id(self.context["request"])
        qs = Label.objects.filter(org_id=org_id, name=name, scope=scope)
        if self.instance is not None:
            qs = qs.exclude(pk=self.instance.pk)

        # An org label that already clashes with a built-in one stays editable as it is.
        is_unchanged = (
            self.instance is not None and name == current_name and parent == current_parent
        )
        if parent is None:
            # Two top-level "Storage" labels side by side could not be told apart.
            if (
                not is_unchanged
                and Label.objects.filter(
                    org__isnull=True, scope=scope, parent__isnull=True, name__iexact=name
                ).exists()
            ):
                raise serializers.ValidationError(
                    {"name": "A built-in label with this name already exists."}
                )
            if qs.filter(parent__isnull=True).exists():
                raise serializers.ValidationError(
                    {"name": "Top-level label with this name already exists."}
                )
        else:
            if qs.filter(parent=parent).exists():
                raise serializers.ValidationError(
                    {"name": "Label with this name already exists under this parent."}
                )

        return attrs
