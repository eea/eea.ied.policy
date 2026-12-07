"""Interfaces for eea.virtualpages."""

import re
from enum import Enum

from plone.autoform import directives as form
from plone.autoform.interfaces import IFormFieldProvider
from plone.dexterity.interfaces import IDexterityContent
from plone.namedfile.field import NamedBlobFile
from plone.supermodel import model
from plone.supermodel.directives import fieldset
from zope import schema
from zope.interface import Interface, provider
from zope.publisher.interfaces.browser import IDefaultBrowserLayer

from eea.virtualpages import EEAMessageFactory as _


def _is_valid_regex(value):
    if not value:
        return True
    try:
        re.compile(value)
    except re.error:
        return False
    return True


class Resolution(str, Enum):
    """Outcome of resolving a virtual ID in a virtual container."""

    KNOWN = "known"
    UNKNOWN = "unknown"
    UNDECIDED = "undecided"


class IEntityResolver(Interface):
    """Authority answering whether a virtual ID exists in a virtual container."""

    def resolve(virtual_id):
        """Return Resolution.KNOWN, UNKNOWN or UNDECIDED for ``virtual_id``."""


class IEeaVirtualPagesLayer(IDefaultBrowserLayer):
    """Marker browser layer for eea.virtualpages."""


class IVirtualPagesContainer(IDexterityContent):
    """Marker auto-applied to instances whose type has the VirtualPages
    behavior enabled. Extends IDexterityContent so our adapter wins over
    plone.dexterity's default IPublishTraverse adapter via specificity."""


class IVirtualPage(IDexterityContent):
    """Marker for the transient proxy returned by the traverser. Use to
    detect virtual context in views, blocks, REST serializers. Extends
    IDexterityContent so adapters/services registered for the marker win
    over generic Dexterity / IContentish registrations via specificity."""


@provider(IFormFieldProvider)
class IVirtualPagesBehavior(model.Schema):
    """Per-instance toggle for virtual sub-page traversal.

    When `virtual_pages_enabled` is True, any sub-name traversed under
    this object resolves to a transient proxy of the object itself. The
    object is its own template.
    """

    fieldset(
        "virtualpages",
        label=_("Virtual Pages"),
        fields=[
            "virtual_pages_enabled",
            "virtual_id_parameter",
            "virtual_id_pattern",
            "virtual_known_ids",
            "virtual_derived_parameters",
        ],
    )

    virtual_pages_enabled = schema.Bool(
        title=_("Activate virtual pages"),
        description=_(
            "When on, any /<this-page>/<id> resolves to a virtual copy "
            "of this page with the sub-name as id."
        ),
        required=False,
        default=False,
    )

    virtual_id_parameter = schema.TextLine(
        title=_("Virtual id parameter name"),
        description=_(
            "Name of the data_query parameter to populate with the "
            "virtual page id (e.g. `localId`). Requires the "
            "'eea.restapi.parameters' (data connections) behavior on "
            "this content type. Leave empty to disable."
        ),
        required=False,
    )

    virtual_id_pattern = schema.TextLine(
        title=_("Virtual ID pattern"),
        description=_(
            "Optional regular expression that a virtual ID must fully match "
            "(e.g. `\\d+` or `[A-Z]{2}\\d{7}`). IDs that do not match return "
            "404 before consulting the known-ID file. On a Discodata connector "
            "container without a known-ID file yet, setting an ID pattern also "
            "enables the cold-start row-query fallback until the first refresh."
        ),
        required=False,
        constraint=_is_valid_regex,
    )

    form.read_permission(virtual_known_ids="cmf.ModifyPortalContent")
    virtual_known_ids = NamedBlobFile(
        title=_("Known-ID file"),
        description=_(
            "Plain-text file with one known virtual ID per line. "
            "Virtual IDs absent from this file return 404 without querying Discodata."
        ),
        required=False,
    )

    virtual_derived_parameters = schema.List(
        title=_("Derived parameters"),
        description=_(
            "Optional list of entity-row column names copied into the virtual "
            "page's filters on plain page requests (e.g. `code_2000`, `site_name`). "
            "The container's SQL must return at most one row per virtual ID."
        ),
        value_type=schema.TextLine(),
        required=False,
        default=[],
    )


@provider(IFormFieldProvider)
class IFileField(model.Schema):
    """Optional file field for content types."""

    file = NamedBlobFile(
        title=_("File"),
        required=False,
    )
