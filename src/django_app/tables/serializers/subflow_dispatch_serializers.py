from rest_framework import serializers


class SubflowDispatchRequestSerializer(serializers.Serializer):
    node_id = serializers.IntegerField(help_text="The Subflow node with separate_session on.")
    input = serializers.DictField(
        help_text="Values the node's input_map read; merged into the child's Start variables."
    )


class SubflowDispatchResultSerializer(serializers.Serializer):
    started = serializers.BooleanField(help_text="True when a crew instance received the child.")
    session_id = serializers.IntegerField(
        allow_null=True, help_text="The child session, also when it failed to start."
    )
    error = serializers.CharField(allow_null=True, help_text="Why the child did not start.")
