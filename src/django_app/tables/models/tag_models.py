from django.db import models


class Tag(models.Model):
    name = models.CharField()
    predefined = models.BooleanField(default=False)

    class Meta:
        abstract = True


class GraphTag(Tag): ...
