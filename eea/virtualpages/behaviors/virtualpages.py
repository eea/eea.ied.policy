"""VirtualPages behavior factory."""

from plone.dexterity.interfaces import IDexterityContent
from zope.component import adapter
from zope.interface import implementer

from eea.virtualpages.interfaces import IVirtualPagesBehavior


@implementer(IVirtualPagesBehavior)
@adapter(IDexterityContent)
class VirtualPages:
    """Stores the behavior's fields directly on the content object."""

    def __init__(self, context):
        self.context = context

    @property
    def virtual_pages_enabled(self):
        return bool(getattr(self.context, "virtual_pages_enabled", False))

    @virtual_pages_enabled.setter
    def virtual_pages_enabled(self, value):
        self.context.virtual_pages_enabled = bool(value)

    @property
    def virtual_id_parameter(self):
        return getattr(self.context, "virtual_id_parameter", None) or None

    @virtual_id_parameter.setter
    def virtual_id_parameter(self, value):
        self.context.virtual_id_parameter = value or None

    @property
    def virtual_id_pattern(self):
        return getattr(self.context, "virtual_id_pattern", None) or None

    @virtual_id_pattern.setter
    def virtual_id_pattern(self, value):
        self.context.virtual_id_pattern = value or None

    @property
    def virtual_known_ids(self):
        return getattr(self.context, "virtual_known_ids", None)

    @virtual_known_ids.setter
    def virtual_known_ids(self, value):
        self.context.virtual_known_ids = value

    @property
    def virtual_derived_parameters(self):
        return list(getattr(self.context, "virtual_derived_parameters", None) or [])

    @virtual_derived_parameters.setter
    def virtual_derived_parameters(self, value):
        self.context.virtual_derived_parameters = list(value or [])
