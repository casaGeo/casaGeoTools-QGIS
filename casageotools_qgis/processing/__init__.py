#  Copyright 2026 casaGeo Data + Services GmbH <info@casageo.de>
#
#  Licensed under the Apache License, Version 2.0 (the "License");
#  you may not use this file except in compliance with the License.
#  You may obtain a copy of the License at
#
#      https://www.apache.org/licenses/LICENSE-2.0
#
#  Unless required by applicable law or agreed to in writing, software
#  distributed under the License is distributed on an "AS IS" BASIS,
#  WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
#  See the License for the specific language governing permissions and
#  limitations under the License.
#
#  SPDX-License-Identifier: Apache-2.0

from collections import defaultdict
from collections.abc import Collection, Generator
from enum import StrEnum
from functools import cached_property
from typing import TYPE_CHECKING, Any, ClassVar, Never, Self, cast, override

from qgis.core import (
    Qgis,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsCsException,
    QgsFeature,
    QgsFeatureRequest,
    QgsGeometry,
    QgsNotSupportedException,
    QgsPointXY,
    QgsProcessingAlgorithm,
    QgsProcessingContext,
    QgsProcessingException,
    QgsProcessingFeatureSource,
    QgsProcessingFeedback,
    QgsProcessingParameterDefinition,
    QgsProcessingProvider,
)

from ..resources import LIBRARY_IDENTIFIER, MINIMUM_REQUIRED_LIBRARY_VERSION
from ..utils import (
    Box,
    ModuleNotAvailableError,
    ProcessingFeatureSinkDefinition,
    TrMethod,
    geometry_as_shapely,
    geometry_from_shapely,
    parameter_crs_pairs,
    version_tuple,
)

if TYPE_CHECKING:
    from pandas import DataFrame
    from qgis.PyQt.QtGui import QIcon

    from ..plugin import CasaGeoToolsPlugin


class CasaGeoToolsProcessingProvider(QgsProcessingProvider):
    __tr = TrMethod()

    def __init__(self, plugin: "CasaGeoToolsPlugin") -> None:
        super().__init__()
        self.plugin = plugin

    @override
    def id(self) -> str:
        return self.plugin.identifier

    @override
    def name(self) -> str:
        return self.plugin.name

    @override
    def icon(self) -> "QIcon":
        return self.plugin.icon

    @override
    def loadAlgorithms(self) -> None:
        from .geocode import CasaGeoToolsGeocodeAlgorithm as Geocode
        from .isoline import CasaGeoToolsIsolineAlgorithm as Isoline
        from .poi import CasaGeoToolsPoiAlgorithm as Poi
        from .routes import CasaGeoToolsRoutesAlgorithm as Routes
        from .tsp import CasaGeoToolsTspAlgorithm as Tsp

        self.addAlgorithm(Geocode(self.plugin, mode=Geocode.Mode.SINGLE))
        self.addAlgorithm(Geocode(self.plugin, mode=Geocode.Mode.BATCH))
        self.addAlgorithm(Poi(self.plugin, mode=Poi.Mode.SINGLE))
        self.addAlgorithm(Poi(self.plugin, mode=Poi.Mode.BATCH))
        self.addAlgorithm(Isoline(self.plugin, mode=Isoline.Mode.SINGLE))
        self.addAlgorithm(Isoline(self.plugin, mode=Isoline.Mode.BATCH))
        self.addAlgorithm(Routes(self.plugin, mode=Routes.Mode.SINGLE))
        self.addAlgorithm(Routes(self.plugin, mode=Routes.Mode.BATCH))
        self.addAlgorithm(Routes(self.plugin, mode=Routes.Mode.LINESEGMENT))
        self.addAlgorithm(Tsp(self.plugin))

    # @override
    # def longName(self):
    #     return self.__tr("casaGeoTools for QGIS (version {version})").format(
    #         version=self.versionInfo(),
    #     )
    #
    # @override
    # def versionInfo(self):
    #     return resources.plugin_version()


class CasaGeoToolsProcessingAlgorithm(QgsProcessingAlgorithm):
    __tr = TrMethod()

    algorithm_request_counters: ClassVar = defaultdict(lambda: Box(0))

    def __init__(self, plugin: "CasaGeoToolsPlugin", *, mode: str = "") -> None:
        super().__init__()
        self.plugin = plugin
        self.mode = mode
        self.status_ok = True
        self.status_message = ""

        if (
            (Mode := getattr(self, "Mode", None))
            and isinstance(Mode, type)
            and issubclass(Mode, StrEnum)
        ):
            self.mode = cast("type[StrEnum]", Mode)(mode)

    @cached_property
    def HERE_CRS(self) -> QgsCoordinateReferenceSystem:
        return QgsCoordinateReferenceSystem.fromEpsgId(4326)

    @cached_property
    def request_counter(self) -> Box[int]:
        return self.algorithm_request_counters[self.id()]

    @override
    def createInstance(self) -> Self:
        return self.__class__(self.plugin, mode=self.mode)

    @override
    def canExecute(self) -> tuple[bool, str]:
        return self.status_ok, self.status_message

    @override
    def helpUrl(self) -> str:
        name = self.name()
        return self.plugin.helpUrl(
            f"algorithms/{name.partition('_')[0]}.html",
            f"algorithm-{name.replace('_', '-')}",
        ).toString()

    @override  # New in QGIS 4.4.0
    def externalLinks(self) -> "list[QgsProcessingAlgorithm.ExternalLink]":  # pyright: ignore[reportGeneralTypeIssues, reportAttributeAccessIssue]
        def L(description: str, url: str) -> QgsProcessingAlgorithm.ExternalLink:  # pyright: ignore[reportAttributeAccessIssue]
            link = QgsProcessingAlgorithm.ExternalLink()  # pyright: ignore[reportAttributeAccessIssue]
            link.description = description
            link.url = url
            return link

        return [
            L(
                self.__tr("casaGeoTools – HERE Connector for Python"),
                self.__tr("https://www.casageo.de/en/here-connector-for-python.html"),
            ),
            L(self.__tr("HERE Platform"), "https://www.here.com/platform"),
        ]

    @override
    def initAlgorithm(self, configuration: dict[str | None, Any] | None = None) -> None:
        import importlib.metadata

        # Most of these checks can probably be done once and the results cached
        # in the plugin object. That would force users to restart QGIS after
        # installing dependencies. We just have to make sure we import all
        # required modules so Python keeps them loaded even if they are removed
        # from disk.

        try:
            version_s = importlib.metadata.version(LIBRARY_IDENTIFIER)

            try:
                version_t = version_tuple(version_s)
            except ValueError:
                self.status_ok = False
                self.status_message = self.__tr(
                    "Failed to parse version information for the {module} Python module. "
                    "Please reinstall the module under Plugins > {plugin} > Install Python dependencies."
                ).format(module=LIBRARY_IDENTIFIER, plugin=self.plugin.name)
                return

            if version_t < MINIMUM_REQUIRED_LIBRARY_VERSION:
                self.status_ok = False
                self.status_message = self.__tr(
                    "The {module} library is outdated, please install at least version {version}. "
                    "You can update the library under Plugins > {plugin} > Install Python dependencies."
                ).format(
                    module=LIBRARY_IDENTIFIER,
                    version=".".join(map(str, MINIMUM_REQUIRED_LIBRARY_VERSION)),
                    plugin=self.plugin.name,
                )
                return

            try:
                geom = QgsGeometry.fromPointXY(QgsPointXY())
                geometry_from_shapely(geometry_as_shapely(geom))
            except QgsNotSupportedException as err:
                raise ModuleNotAvailableError("shapely") from err

            if not self.plugin.options.apikey.value():
                self.status_ok = False
                self.status_message = self.__tr(
                    "Please input your API key in the settings. "
                    "You can access the plugin settings under Settings > Options > {plugin}."
                ).format(plugin=self.plugin.name)
                return

            self._initAlgorithm(configuration)
        except (ModuleNotAvailableError, ModuleNotFoundError) as err:
            self.status_ok = False
            self.status_message = self.__tr(
                "The {module} Python module is not installed. "
                "You can install missing Python modules under Plugins > {plugin} > Install Python dependencies. "
                "Restart QGIS afterwards for the changes to take effect."
            ).format(module=err.name, plugin=self.plugin.name)
        except ImportError as err:
            self.status_ok = False
            self.status_message = self.__tr(
                "The {module} module could not be imported: {err}"
            ).format(module=err.name, err=str(err))
        except Exception as err:
            self.status_ok = False
            self.status_message = self.__tr(
                "An error occurred while initializing the algorithm: {err}"
            ).format(err=str(err))

    def _initAlgorithm(self, configuration: dict[str | None, Any] | None) -> None:
        pass

    def _addParameter(
        self,
        parameterDefinition: QgsProcessingParameterDefinition,
        /,
        *,
        createOutput: bool = True,
        modes: Collection[str] | None = None,
    ) -> None:
        if modes is not None and self.mode not in modes:
            return

        if not self.addParameter(parameterDefinition, createOutput):
            msg = f"Could not add parameter {parameterDefinition.name()!r}"
            raise ValueError(msg)

    @override
    def validateInputCrs(
        self, parameters: dict[str | None, Any], context: QgsProcessingContext
    ) -> bool:
        return super().validateInputCrs(parameters, context) and all(
            QgsCoordinateTransform.isTransformationPossible(crs, self.HERE_CRS)
            for _, crs in parameter_crs_pairs(
                self.parameterDefinitions(), parameters, context
            )
            if crs.isValid()
        )

    @override
    def processAlgorithm(
        self,
        parameters: dict[str | None, Any],
        context: QgsProcessingContext,
        feedback: QgsProcessingFeedback | None,
    ) -> dict[str, Any]:
        from pandas import DataFrame

        if feedback is None:
            feedback = QgsProcessingFeedback(logFeedback=False)

        self.request_counter.value += 1

        feedback.setProgressText(self._convertInputGeometriesMessage())
        queries = self._convertInputGeometries(parameters, context, feedback)

        if queries.empty:
            feedback.pushInfo(self.__tr("No valid features in input layer"))
            results = DataFrame()
        else:
            feedback.setProgressText(self._calculateResultsMessage())
            results = self._calculateResults(parameters, context, feedback, queries)

        feedback.setProgressText(self._writeOutputGeometriesMessage())
        return self._writeOutputGeometries(parameters, context, feedback, results)

    def _convertInputGeometriesMessage(self) -> str:
        return self.__tr("Converting input geometries")

    def _convertInputGeometries(
        self,
        parameters: dict[str | None, Any],
        context: QgsProcessingContext,
        feedback: QgsProcessingFeedback,
    ) -> "DataFrame":
        raise NotImplementedError

    def _calculateResultsMessage(self) -> str:
        return self.__tr("Calculating results")

    def _calculateResults(
        self,
        parameters: dict[str | None, Any],
        context: QgsProcessingContext,
        feedback: QgsProcessingFeedback,
        queries: "DataFrame",
    ) -> "DataFrame":
        raise NotImplementedError

    def _writeOutputGeometriesMessage(self) -> str:
        return self.__tr("Converting results")

    def _writeOutputGeometries(
        self,
        parameters: dict[str | None, Any],
        context: QgsProcessingContext,
        feedback: QgsProcessingFeedback,
        results: "DataFrame",
    ) -> dict[str, str]:
        raise NotImplementedError

    # Helper methods

    def _getSource(
        self,
        name: str,
        parameters: dict[str | None, Any],
        context: QgsProcessingContext,
    ) -> QgsProcessingFeatureSource:
        source = self.parameterAsSource(parameters, name, context)
        if source is None:
            raise QgsProcessingException(self.invalidSourceError(parameters, name))
        return source

    def _getSink(
        self,
        name: str,
        parameters: dict[str | None, Any],
        context: QgsProcessingContext,
    ) -> ProcessingFeatureSinkDefinition:
        props = self.sinkProperties(name, parameters, context, {})
        if props.availability == Qgis.ProcessingPropertyAvailability.NotAvailable:
            raise QgsProcessingException(self.invalidSinkError(parameters, name))

        sink, dest = self.parameterAsSink(
            parameters,
            name,
            context,
            props.fields,
            props.wkbType,
            props.crs,
        )
        if sink is None:
            raise QgsProcessingException(self.invalidSinkError(parameters, name))

        return ProcessingFeatureSinkDefinition(
            name=name,
            props=props,
            dest=dest,
            sink=sink,
        )

    def _parameterAsTransformedPoint(
        self,
        name: str,
        crs: QgsCoordinateReferenceSystem,
        parameters: dict[str | None, Any],
        context: QgsProcessingContext,
    ) -> QgsPointXY:
        point = self.parameterAsPoint(parameters, name, context)
        if point.isEmpty():
            return point

        sourcecrs = self.parameterAsPointCrs(parameters, name, context)
        destcrs = crs
        xform = QgsCoordinateTransform(sourcecrs, destcrs, context.transformContext())
        if not xform.isValid():
            msg = self.__tr(
                "Unable to construct a coordinate transformation from {sourcecrs} to {destcrs} for parameter {parameter}"
            ).format(
                sourcecrs=sourcecrs.authid(),
                destcrs=destcrs.authid(),
                parameter=name,
            )
            raise QgsProcessingException(msg)

        try:
            return xform.transform(point)
        except QgsCsException as err:
            msg = self.__tr(
                "Coordinate transformation failed for parameter {parameter}: {error}"
            ).format(parameter=name, error=err)
            raise QgsProcessingException(msg) from err

    def _featureRequest(
        self,
        context: QgsProcessingContext,
        feedback: QgsProcessingFeedback,
    ) -> QgsFeatureRequest:
        request = QgsFeatureRequest()
        request.setExpressionContext(context.expressionContext())
        request.setFeedback(feedback)
        request.setTransformErrorCallback(self._onTransformError)
        request.setDestinationCrs(self.HERE_CRS, context.transformContext())
        return request

    def _resultsOf(
        self, df: "DataFrame", /, feedback: QgsProcessingFeedback
    ) -> Generator[Any]:
        for result in df.itertuples():
            # We DO NOT check for feedback.isCanceled() because we never want to skip already computed results.

            if error_code := getattr(result, "error_code", None):
                if error_message := getattr(result, "error_message", None):
                    error = self.__tr("Error ({code}): {message}").format(
                        code=error_code, message=error_message
                    )
                else:
                    error = self.__tr("Error ({code})").format(code=error_code)

                feedback.reportError(error)

            yield result

    def _onTransformError(self, feature: QgsFeature) -> Never:
        msg = self.__tr("Reprojection of feature {featid} failed").format(
            featid=feature.id()
        )
        raise QgsProcessingException(msg)
