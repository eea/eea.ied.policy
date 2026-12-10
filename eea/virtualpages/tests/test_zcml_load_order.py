"""Tests that eea.virtualpages ZCML works when loaded before eea.api.dataconnector."""

import unittest

from plone.app.testing import PLONE_FIXTURE, IntegrationTesting, PloneSandboxLayer
from plone.restapi.interfaces import IExpandableElement
from zope.component import getGlobalSiteManager
from zope.configuration import xmlconfig
from zope.interface import Interface
from zope.publisher.interfaces.browser import IDefaultBrowserLayer

from eea.api.dataconnector.interfaces import IConnectorDataProvider, IFileDataProvider
from eea.virtualpages.connector_data import VirtualContainerConnectorData
from eea.virtualpages.interfaces import IEeaVirtualPagesLayer, IVirtualPagesContainer
from eea.virtualpages.services.refresh import VirtualIdsRefreshPost


class VirtualPagesFirstZCMLLayer(PloneSandboxLayer):
    """Load eea.virtualpages ZCML before eea.api.dataconnector."""

    defaultBases = (PLONE_FIXTURE,)

    def setUpZope(self, app, configurationContext):
        import collective.folderishtypes
        import plone.app.contenttypes
        import plone.restapi
        import plone.volto

        import eea.api.dataconnector
        import eea.schema.slate
        import eea.virtualpages

        for package in (
            plone.app.contenttypes,
            plone.restapi,
            plone.volto,
            collective.folderishtypes,
            eea.schema.slate,
        ):
            xmlconfig.file("configure.zcml", package, context=configurationContext)

        self["feature_before_virtualpages"] = configurationContext.hasFeature(
            "eea-dataconnector-virtual-ids"
        )
        xmlconfig.file("configure.zcml", eea.virtualpages, context=configurationContext)
        self["feature_after_virtualpages"] = configurationContext.hasFeature(
            "eea-dataconnector-virtual-ids"
        )
        xmlconfig.file(
            "configure.zcml", eea.api.dataconnector, context=configurationContext
        )


VIRTUALPAGES_FIRST_FIXTURE = VirtualPagesFirstZCMLLayer()
VIRTUALPAGES_FIRST_TESTING = IntegrationTesting(
    bases=(VIRTUALPAGES_FIRST_FIXTURE,),
    name="VirtualPagesFirstZCMLLayer:Integration",
)


class TestZCMLLoadOrder(unittest.TestCase):
    """Verify conditional dataconnector registrations regardless of ZCML order."""

    layer = VIRTUALPAGES_FIRST_TESTING

    def test_virtualpages_before_dataconnector_registers_refresh_and_auto_expand(self):
        self.assertFalse(self.layer["feature_before_virtualpages"])
        self.assertTrue(self.layer["feature_after_virtualpages"])

        gsm = getGlobalSiteManager()

        refresh_factory = gsm.adapters.lookup(
            (IVirtualPagesContainer, IDefaultBrowserLayer),
            Interface,
            "POST_application_json_@virtual-ids-refresh",
        )
        self.assertIsNotNone(refresh_factory)
        self.assertTrue(issubclass(refresh_factory, VirtualIdsRefreshPost))

        for provider_iface in (IConnectorDataProvider, IFileDataProvider):
            expander = gsm.adapters.lookup(
                (provider_iface, IEeaVirtualPagesLayer),
                IExpandableElement,
                "connector-data",
            )
            self.assertIs(expander, VirtualContainerConnectorData)


def test_suite():
    """Test suite."""
    return unittest.defaultTestLoader.loadTestsFromName(__name__)
