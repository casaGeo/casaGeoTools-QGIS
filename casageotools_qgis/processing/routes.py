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

from datetime import datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Any, override

from qgis.core import (
    Qgis,
    QgsFeature,
    QgsFeatureSink,
    QgsField,
    QgsFields,
    QgsPointXY,
    QgsProcessingAlgorithm,
    QgsProcessingContext,
    QgsProcessingException,  # pyright: ignore[reportAttributeAccessIssue]
    QgsProcessingFeedback,
    QgsProcessingParameterBoolean,
    QgsProcessingParameterDateTime,
    QgsProcessingParameterEnum,
    QgsProcessingParameterExpression,
    QgsProcessingParameterFeatureSink,
    QgsProcessingParameterFeatureSource,
    QgsProcessingParameterField,
    QgsProcessingParameterNumber,
    QgsProcessingParameterPoint,
    QgsProcessingParameterString,
)
from qgis.PyQt.QtCore import QMetaType

from ..utils import (
    ProcessingFeatureSinkDefinition,
    TrMethod,
    and_then,
    features_of,
    geometry_as_shapely,
    geometry_from_shapely,
    isodatetime,
)
from . import CasaGeoToolsProcessingAlgorithm

if TYPE_CHECKING:
    from geopandas import GeoDataFrame
    from pandas import DataFrame


class CasaGeoToolsRoutesAlgorithm(CasaGeoToolsProcessingAlgorithm):
    __tr = TrMethod()

    class Mode(StrEnum):
        SINGLE = "single"
        BATCH = "batch"
        LINESEGMENT = "linesegment"

    INPUT_LAYER = "INPUT_LAYER"

    REQUEST_ID = "REQUEST_ID"
    REQUEST_ID_FIELD = "REQUEST_ID_FIELD"

    ORIGIN = "ORIGIN"
    ORIGIN_LONGITUDE_FIELD = "ORIGIN_LONGITUDE_FIELD"
    ORIGIN_LATITUDE_FIELD = "ORIGIN_LATITUDE_FIELD"

    DESTINATION = "DESTINATION"
    DESTINATION_LONGITUDE_FIELD = "DESTINATION_LONGITUDE_FIELD"
    DESTINATION_LATITUDE_FIELD = "DESTINATION_LATITUDE_FIELD"

    ALTERNATIVES = "ALTERNATIVES"
    ALTERNATIVES_FIELD = "ALTERNATIVES_FIELD"

    TRANSPORT_MODE = "TRANSPORT_MODE"
    TRANSPORT_MODE_FIELD = "TRANSPORT_MODE_FIELD"

    ROUTING_MODE = "ROUTING_MODE"
    ROUTING_MODE_FIELD = "ROUTING_MODE_FIELD"

    DEPARTURE_TIME = "DEPARTURE_TIME"
    DEPARTURE_TIME_FIELD = "DEPARTURE_TIME_FIELD"

    ARRIVAL_TIME = "ARRIVAL_TIME"
    ARRIVAL_TIME_FIELD = "ARRIVAL_TIME_FIELD"

    TRAFFIC = "TRAFFIC"
    TRAFFIC_FIELD = "TRAFFIC_FIELD"

    AVOID_FEATURES = "AVOID_FEATURES"
    AVOID_FEATURES_FIELD = "AVOID_FEATURES_FIELD"

    EXCLUDE_COUNTRIES = "EXCLUDE_COUNTRIES"
    EXCLUDE_COUNTRIES_FIELD = "EXCLUDE_COUNTRIES_FIELD"

    OUTPUT_ROUTES = "OUTPUT_ROUTES"
    OUTPUT_NAVIGATIONS = "OUTPUT_NAVIGATIONS"

    @override
    def displayName(self) -> str:
        match self.Mode(self.mode):
            case self.Mode.SINGLE:
                return self.__tr("casaGeoRoutes (Single Mode)", "Algorithm")
            case self.Mode.BATCH:
                return self.__tr("casaGeoRoutes (Batch Mode)", "Algorithm")
            case self.Mode.LINESEGMENT:
                return self.__tr("casaGeoRoutes (Straight-Line Distance)", "Algorithm")

    @override
    def name(self) -> str:
        match self.Mode(self.mode):
            case self.Mode.SINGLE:
                return "routes_single"
            case self.Mode.BATCH:
                return "routes_batch"
            case self.Mode.LINESEGMENT:
                return "routes_linesegment"

    @override
    def shortDescription(self) -> str:
        match self.Mode(self.mode):
            case self.Mode.SINGLE:
                return self.__tr("Calculate routes between two locations.")
            case self.Mode.BATCH:
                return self.__tr(
                    "Calculate routes between pairs of locations where the origin and destination are specified as numeric coordinates."
                )
            case self.Mode.LINESEGMENT:
                return self.__tr(
                    "Calculate routes between pairs of locations where the origin and destination are specified as a line segment."
                )

    @override
    def shortHelpString(self) -> str:
        match self.Mode(self.mode):
            case self.Mode.SINGLE:
                return self.__tr(
                    "Click the three-dot button (…) next to each input to select the start and destination on the QGIS map. "
                    "casaGeoRoutes uses the HERE platform to calculate and display the route on the map. "
                    "Step-by-step route instructions are available on request. "
                    "Coordinates in other coordinate reference systems are transformed to WGS 84 before processing."
                )
            case self.Mode.BATCH:
                return self.__tr(
                    "Select a QGIS layer containing the X and Y coordinates of the start and destination for each route. "
                    "For each record, casaGeoRoutes uses the HERE platform to calculate and display the route on the map. "
                    "Step-by-step route instructions are available on request. "
                    "Coordinates in other coordinate reference systems are transformed to WGS 84 before processing."
                )
            case self.Mode.LINESEGMENT:
                return self.__tr(
                    "Select the start and destination on the QGIS map using the three-dot buttons (…), "
                    "or select a line layer containing straight-line connections. "
                    "For each line, casaGeoRoutes reads the start and end points directly from the geometry. "
                    "It uses the HERE platform to calculate a route between the two points. "
                    "Coordinates in other coordinate reference systems are transformed to WGS 84 before processing."
                )

    @override
    def _initAlgorithm(self, configuration: dict[str | None, Any] | None) -> None:
        from casageo.spatial import (
            DEFAULT_ALTERNATIVE_ROUTES,
            DEFAULT_ROUTING_MODE,
            DEFAULT_TRANSPORT_MODE,
            MAXIMUM_ALTERNATIVE_ROUTES,
            MINIMUM_ALTERNATIVE_ROUTES,
            AvoidableFeature,
            RoutingMode,
            TransportMode,
        )

        translations = self.plugin.translations
        trTransportMode = translations.translateTransportMode
        trRoutingMode = translations.translateRoutingMode
        trAvoidableFeature = translations.translateAvoidableFeature

        self._addParameter(
            QgsProcessingParameterFeatureSource(
                self.INPUT_LAYER,
                self.__tr("Layer of origin and destination coordinates"),
                [Qgis.ProcessingSourceType.Vector],
            ),
            modes={self.Mode.BATCH},
        )
        self._addParameter(
            QgsProcessingParameterFeatureSource(
                self.INPUT_LAYER,
                self.__tr("Layer of line segments defining origin and destination"),
                [Qgis.ProcessingSourceType.VectorLine],
            ),
            modes={self.Mode.LINESEGMENT},
        )

        self._addParameter(
            QgsProcessingParameterNumber(
                self.REQUEST_ID,
                self.__tr("Request ID", "Parameter"),
                type=Qgis.ProcessingNumberParameterType.Integer,
                defaultValue=self.request_counter.value + 1,
                minValue=0,
            ),
            modes={self.Mode.SINGLE},
        )
        self._addParameter(
            QgsProcessingParameterField(
                self.REQUEST_ID_FIELD,
                self.__tr("Request ID field", "Parameter"),
                parentLayerParameterName=self.INPUT_LAYER,
                type=Qgis.ProcessingFieldParameterDataType.Numeric,
                optional=True,
            ),
            modes={self.Mode.BATCH, self.Mode.LINESEGMENT},
        )

        self._addParameter(
            QgsProcessingParameterPoint(
                self.ORIGIN,
                self.__tr("Origin coordinates", "Parameter"),
            ),
            modes={self.Mode.SINGLE},
        )
        self._addParameter(
            QgsProcessingParameterField(
                self.ORIGIN_LONGITUDE_FIELD,
                self.__tr("Origin longitude field", "Parameter"),
                parentLayerParameterName=self.INPUT_LAYER,
                type=Qgis.ProcessingFieldParameterDataType.Numeric,
            ),
            modes={self.Mode.BATCH},
        )
        self._addParameter(
            QgsProcessingParameterField(
                self.ORIGIN_LATITUDE_FIELD,
                self.__tr("Origin latitude field", "Parameter"),
                parentLayerParameterName=self.INPUT_LAYER,
                type=Qgis.ProcessingFieldParameterDataType.Numeric,
            ),
            modes={self.Mode.BATCH},
        )

        self._addParameter(
            QgsProcessingParameterPoint(
                self.DESTINATION,
                self.__tr("Destination coordinates", "Parameter"),
            ),
            modes={self.Mode.SINGLE},
        )
        self._addParameter(
            QgsProcessingParameterField(
                self.DESTINATION_LONGITUDE_FIELD,
                self.__tr("Destination longitude field", "Parameter"),
                parentLayerParameterName=self.INPUT_LAYER,
                type=Qgis.ProcessingFieldParameterDataType.Numeric,
            ),
            modes={self.Mode.BATCH},
        )
        self._addParameter(
            QgsProcessingParameterField(
                self.DESTINATION_LATITUDE_FIELD,
                self.__tr("Destination latitude field", "Parameter"),
                parentLayerParameterName=self.INPUT_LAYER,
                type=Qgis.ProcessingFieldParameterDataType.Numeric,
            ),
            modes={self.Mode.BATCH},
        )

        self._addParameter(
            QgsProcessingParameterNumber(
                self.ALTERNATIVES,
                self.__tr("Number of alternative routes", "Parameter"),
                Qgis.ProcessingNumberParameterType.Integer,
                minValue=MINIMUM_ALTERNATIVE_ROUTES,
                maxValue=MAXIMUM_ALTERNATIVE_ROUTES,
                defaultValue=DEFAULT_ALTERNATIVE_ROUTES,
            )
        )
        self._addParameter(
            QgsProcessingParameterField(
                self.ALTERNATIVES_FIELD,
                self.__tr("Number of alternative routes (field)", "Parameter"),
                parentLayerParameterName=self.INPUT_LAYER,
                type=Qgis.ProcessingFieldParameterDataType.Numeric,
                optional=True,
            ),
            modes={self.Mode.BATCH, self.Mode.LINESEGMENT},
        )

        self._addParameter(
            QgsProcessingParameterEnum(
                self.TRANSPORT_MODE,
                self.__tr("Transport mode", "Parameter"),
                options=map(trTransportMode, TransportMode),
                defaultValue=trTransportMode(DEFAULT_TRANSPORT_MODE),
            )
        )
        self._addParameter(
            QgsProcessingParameterField(
                self.TRANSPORT_MODE_FIELD,
                self.__tr("Transport mode (field)", "Parameter"),
                parentLayerParameterName=self.INPUT_LAYER,
                type=Qgis.ProcessingFieldParameterDataType.String,
                optional=True,
            ),
            modes={self.Mode.BATCH, self.Mode.LINESEGMENT},
        )

        self._addParameter(
            QgsProcessingParameterEnum(
                self.ROUTING_MODE,
                self.__tr("Routing mode", "Parameter"),
                options=map(trRoutingMode, RoutingMode),
                defaultValue=trRoutingMode(DEFAULT_ROUTING_MODE),
            )
        )
        self._addParameter(
            QgsProcessingParameterField(
                self.ROUTING_MODE_FIELD,
                self.__tr("Routing mode (field)", "Parameter"),
                parentLayerParameterName=self.INPUT_LAYER,
                type=Qgis.ProcessingFieldParameterDataType.String,
                optional=True,
            ),
            modes={self.Mode.BATCH, self.Mode.LINESEGMENT},
        )

        self._addParameter(
            QgsProcessingParameterDateTime(
                self.DEPARTURE_TIME,
                self.__tr("Departure time", "Parameter"),
                optional=True,
            )
        )
        self._addParameter(
            QgsProcessingParameterField(
                self.DEPARTURE_TIME_FIELD,
                self.__tr("Departure time (field)", "Parameter"),
                parentLayerParameterName=self.INPUT_LAYER,
                type=Qgis.ProcessingFieldParameterDataType.DateTime,
                optional=True,
            ),
            modes={self.Mode.BATCH, self.Mode.LINESEGMENT},
        )

        self._addParameter(
            QgsProcessingParameterDateTime(
                self.ARRIVAL_TIME,
                self.__tr("Arrival time", "Parameter"),
                optional=True,
            )
        )
        self._addParameter(
            QgsProcessingParameterField(
                self.ARRIVAL_TIME_FIELD,
                self.__tr("Arrival time (field)", "Parameter"),
                parentLayerParameterName=self.INPUT_LAYER,
                type=Qgis.ProcessingFieldParameterDataType.DateTime,
                optional=True,
            ),
            modes={self.Mode.BATCH, self.Mode.LINESEGMENT},
        )

        self._addParameter(
            QgsProcessingParameterBoolean(
                self.TRAFFIC,
                self.__tr("Traffic enabled", "Parameter"),
                defaultValue=False,
            )
        )
        self._addParameter(
            QgsProcessingParameterField(
                self.TRAFFIC_FIELD,
                self.__tr("Traffic enabled (field)", "Parameter"),
                parentLayerParameterName=self.INPUT_LAYER,
                type=Qgis.ProcessingFieldParameterDataType.Boolean,
                optional=True,
            ),
            modes={self.Mode.BATCH, self.Mode.LINESEGMENT},
        )

        self._addParameter(
            QgsProcessingParameterEnum(
                self.AVOID_FEATURES,
                self.__tr("Avoid features", "Parameter"),
                options=map(trAvoidableFeature, AvoidableFeature),
                allowMultiple=True,
                optional=True,
            )
        )
        self._addParameter(
            QgsProcessingParameterField(
                self.AVOID_FEATURES_FIELD,
                self.__tr("Avoid features (field)", "Parameter"),
                parentLayerParameterName=self.INPUT_LAYER,
                type=Qgis.ProcessingFieldParameterDataType.String,
                optional=True,
            ),
            modes={self.Mode.BATCH, self.Mode.LINESEGMENT},
        )

        self._addParameter(
            QgsProcessingParameterString(
                self.EXCLUDE_COUNTRIES,
                self.__tr("Exclude countries (separated by commas)", "Parameter"),
                optional=True,
            )
        )
        self._addParameter(
            QgsProcessingParameterField(
                self.EXCLUDE_COUNTRIES_FIELD,
                self.__tr("Exclude countries (field)", "Parameter"),
                parentLayerParameterName=self.INPUT_LAYER,
                type=Qgis.ProcessingFieldParameterDataType.String,
                optional=True,
            ),
            modes={self.Mode.BATCH, self.Mode.LINESEGMENT},
        )

        self._addParameter(
            QgsProcessingParameterFeatureSink(
                self.OUTPUT_ROUTES,
                self.__tr("Routes", "Output Layer"),
                Qgis.ProcessingSourceType.VectorLine,
            )
        )

        self._addParameter(
            QgsProcessingParameterFeatureSink(
                self.OUTPUT_NAVIGATIONS,
                self.__tr("Navigation points", "Output Layer"),
                Qgis.ProcessingSourceType.VectorPoint,
            )
        )

    @override
    def sinkProperties(
        self,
        sink: str | None,
        parameters: dict[str | None, Any],
        context: QgsProcessingContext,
        sourceProperties: dict[str | None, QgsProcessingAlgorithm.VectorProperties],
    ) -> QgsProcessingAlgorithm.VectorProperties:
        match sink:
            case self.OUTPUT_ROUTES:
                props = QgsProcessingAlgorithm.VectorProperties()
                props.availability = Qgis.ProcessingPropertyAvailability.Available
                props.crs = self.HERE_CRS
                # TODO: Make this a MultiLineStringZM with elevation and time datapoints.
                props.wkbType = Qgis.WkbType.MultiLineString
                props.fields.append([
                    QgsField("id", QMetaType.Type.Int),
                    QgsField("subid", QMetaType.Type.Int),
                    QgsField("length", QMetaType.Type.Double),
                    QgsField("duration", QMetaType.Type.Double),
                    QgsField("timestamp", QMetaType.Type.QDateTime),
                    QgsField("error_code", QMetaType.Type.QString),
                    QgsField("error_message", QMetaType.Type.QString),
                ])
                return props

            case self.OUTPUT_NAVIGATIONS:
                props = QgsProcessingAlgorithm.VectorProperties()
                props.availability = Qgis.ProcessingPropertyAvailability.Available
                props.crs = self.HERE_CRS
                props.wkbType = Qgis.WkbType.Point
                props.fields.append([
                    QgsField("id", QMetaType.Type.Int),
                    QgsField("subid", QMetaType.Type.Int),
                    QgsField("navid", QMetaType.Type.Int),
                    QgsField("placename", QMetaType.Type.QString),
                    QgsField("longitude", QMetaType.Type.Double),
                    QgsField("latitude", QMetaType.Type.Double),
                    # QgsField("datetime", QMetaType.Type.QDateTime),
                ])
                return props

        return super().sinkProperties(sink, parameters, context, sourceProperties)

    @override
    def _convertInputGeometries(
        self,
        parameters: dict[str | None, Any],
        context: QgsProcessingContext,
        feedback: QgsProcessingFeedback,
    ) -> "DataFrame":
        match self.Mode(self.mode):
            case self.Mode.SINGLE:
                return self._convertInputGeometriesSingle(parameters, context, feedback)
            case self.Mode.BATCH:
                return self._convertInputGeometriesBatch(parameters, context, feedback)
            case self.Mode.LINESEGMENT:
                return self._convertInputGeometriesLineSegment(
                    parameters, context, feedback
                )

    def _convertInputGeometriesSingle(
        self,
        parameters: dict[str | None, Any],
        context: QgsProcessingContext,
        feedback: QgsProcessingFeedback,
    ) -> "DataFrame":
        from pandas import DataFrame

        origin = self._parameterAsTransformedPoint(
            self.ORIGIN, self.HERE_CRS, parameters, context
        )
        destination = self._parameterAsTransformedPoint(
            self.DESTINATION, self.HERE_CRS, parameters, context
        )

        return DataFrame([
            {
                "origin_longitude": origin.x(),
                "origin_latitude": origin.y(),
                "destination_longitude": destination.x(),
                "destination_latitude": destination.y(),
            }
        ])

    def _convertInputGeometriesBatch(
        self,
        parameters: dict[str | None, Any],
        context: QgsProcessingContext,
        feedback: QgsProcessingFeedback,
    ) -> "DataFrame":
        from pandas import DataFrame

        def getString(name: str, /) -> str:
            return self.parameterAsString(parameters, name, context)

        source = self._getSource(self.INPUT_LAYER, parameters, context)
        fields = [
            request_id_field := getString(self.REQUEST_ID_FIELD),
            origin_longitude_field := getString(self.ORIGIN_LONGITUDE_FIELD),
            origin_latitude_field := getString(self.ORIGIN_LATITUDE_FIELD),
            destination_longitude_field := getString(self.DESTINATION_LONGITUDE_FIELD),
            destination_latitude_field := getString(self.DESTINATION_LATITUDE_FIELD),
            alternatives_field := getString(self.ALTERNATIVES_FIELD),
            transport_mode_field := getString(self.TRANSPORT_MODE_FIELD),
            routing_mode_field := getString(self.ROUTING_MODE_FIELD),
            departure_time_field := getString(self.DEPARTURE_TIME_FIELD),
            arrival_time_field := getString(self.ARRIVAL_TIME_FIELD),
            traffic_field := getString(self.TRAFFIC_FIELD),
            avoid_features_field := getString(self.AVOID_FEATURES_FIELD),
            exclude_countries_field := getString(self.EXCLUDE_COUNTRIES_FIELD),
        ]

        request = self._featureRequest(context, feedback)
        request.setSubsetOfAttributes((f for f in fields if f), source.fields())
        request.setFlags(Qgis.FeatureRequestFlag.NoGeometry)

        data = []
        for feature in features_of(source, request):
            data.append(row := {})
            row["id"] = feature[f] if (f := request_id_field) else feature.id()
            row["origin_longitude"] = feature[origin_longitude_field]
            row["origin_latitude"] = feature[origin_latitude_field]
            row["destination_longitude"] = feature[destination_longitude_field]
            row["destination_latitude"] = feature[destination_latitude_field]
            if f := alternatives_field:
                row["alternatives"] = feature[f]
            if f := transport_mode_field:
                row["transport_mode"] = feature[f]
            if f := routing_mode_field:
                row["routing_mode"] = feature[f]
            if f := departure_time_field:
                row["departure_time"] = isodatetime(feature[f])
            if f := arrival_time_field:
                row["arrival_time"] = isodatetime(feature[f])
            if f := traffic_field:
                row["traffic"] = feature[f]
            if f := avoid_features_field:
                row["avoid_features"] = feature[f]
            if f := exclude_countries_field:
                row["exclude_countries"] = feature[f]

        return DataFrame(data)

    def _convertInputGeometriesLineSegment(
        self,
        parameters: dict[str | None, Any],
        context: QgsProcessingContext,
        feedback: QgsProcessingFeedback,
    ) -> "DataFrame":
        from pandas import DataFrame

        def getString(name: str, /) -> str:
            return self.parameterAsString(parameters, name, context)

        def toEndpoints(feature: QgsFeature) -> tuple[QgsPointXY, QgsPointXY]:
            # FIXME: Better error messages.
            try:
                origin, destination = feature.geometry().asPolyline()
            except (TypeError, ValueError) as err:
                msg = self.__tr(
                    "Invalid geometry on feature {featureid}: {error}"
                ).format(featureid=feature.id(), error=err)
                raise QgsProcessingException(msg) from err
            return (origin, destination)

        source = self._getSource(self.INPUT_LAYER, parameters, context)
        fields = [
            request_id_field := getString(self.REQUEST_ID_FIELD),
            alternatives_field := getString(self.ALTERNATIVES_FIELD),
            transport_mode_field := getString(self.TRANSPORT_MODE_FIELD),
            routing_mode_field := getString(self.ROUTING_MODE_FIELD),
            departure_time_field := getString(self.DEPARTURE_TIME_FIELD),
            arrival_time_field := getString(self.ARRIVAL_TIME_FIELD),
            traffic_field := getString(self.TRAFFIC_FIELD),
            avoid_features_field := getString(self.AVOID_FEATURES_FIELD),
            exclude_countries_field := getString(self.EXCLUDE_COUNTRIES_FIELD),
        ]

        request = self._featureRequest(context, feedback)
        request.setSubsetOfAttributes((f for f in fields if f), source.fields())

        data = []
        for feature in features_of(source, request):
            data.append(row := {})
            origin, destination = toEndpoints(feature)
            row["id"] = feature[f] if (f := request_id_field) else feature.id()
            row["origin_longitude"] = origin.x()
            row["origin_latitude"] = origin.y()
            row["destination_longitude"] = destination.x()
            row["destination_latitude"] = destination.y()
            if f := alternatives_field:
                row["alternatives"] = feature[f]
            if f := transport_mode_field:
                row["transport_mode"] = feature[f]
            if f := routing_mode_field:
                row["routing_mode"] = feature[f]
            if f := departure_time_field:
                row["departure_time"] = isodatetime(feature[f])
            if f := arrival_time_field:
                row["arrival_time"] = isodatetime(feature[f])
            if f := traffic_field:
                row["traffic"] = feature[f]
            if f := avoid_features_field:
                row["avoid_features"] = feature[f]
            if f := exclude_countries_field:
                row["exclude_countries"] = feature[f]

        return DataFrame(data)

    @override
    def _calculateResultsMessage(self) -> str:
        return self.__tr("Calculating routes")

    @override
    def _calculateResults(
        self,
        parameters: dict[str | None, Any],
        context: QgsProcessingContext,
        feedback: QgsProcessingFeedback,
        queries: "DataFrame",
    ) -> "GeoDataFrame":
        import casageo.spatial
        from casageo.spatial import (
            AvoidableFeature,
            RoutingMode,
            TransportMode,
        )
        from casageo.tools import CasaGeoError

        AVOIDABLE_FEATURES = list(AvoidableFeature)
        ROUTING_MODES = list(RoutingMode)
        TRANSPORT_MODES = list(TransportMode)

        client = self.plugin.casaGeoClient(feedback)

        alternatives = self.parameterAsInt(parameters, self.ALTERNATIVES, context)
        transport_index = self.parameterAsEnum(parameters, self.TRANSPORT_MODE, context)
        routing_index = self.parameterAsEnum(parameters, self.ROUTING_MODE, context)
        departure_time = self.parameterAsDateTime(
            parameters, self.DEPARTURE_TIME, context
        )
        arrival_time = self.parameterAsDateTime(parameters, self.ARRIVAL_TIME, context)
        traffic_enabled = self.parameterAsBool(parameters, self.TRAFFIC, context)
        avoid_features_indices = self.parameterAsEnums(
            parameters, self.AVOID_FEATURES, context
        )
        exclude_countries = self.parameterAsString(
            parameters, self.EXCLUDE_COUNTRIES, context
        )

        defaults = {
            "alternatives": alternatives,
            "transport_mode": TRANSPORT_MODES[transport_index],
            "routing_mode": ROUTING_MODES[routing_index],
            "departure_time": isodatetime(departure_time),
            "arrival_time": isodatetime(arrival_time),
            "traffic": traffic_enabled,
            "avoid_features": [AVOIDABLE_FEATURES[i] for i in avoid_features_indices],
            "exclude_countries": exclude_countries,
        }

        try:
            return casageo.spatial.routes(
                client,
                queries,
                defaults,
                departure_info=True,
                arrival_info=True,
                coordinates=True,
            )
        except CasaGeoError as err:
            raise QgsProcessingException(str(err)) from err

    @override
    def _writeOutputGeometries(
        self,
        parameters: dict[str | None, Any],
        context: QgsProcessingContext,
        feedback: QgsProcessingFeedback,
        results: "DataFrame",
    ) -> dict[str, str]:
        """Convert results to features and write them to the feature sink."""

        routes = self._getSink(self.OUTPUT_ROUTES, parameters, context)
        navigations = self._getSink(self.OUTPUT_NAVIGATIONS, parameters, context)

        def addFeature(
            output: ProcessingFeatureSinkDefinition, feature: QgsFeature
        ) -> None:
            if not output.sink.addFeature(feature, QgsFeatureSink.Flag.FastInsert):
                error = self.writeFeatureError(output.sink, parameters, output.name)
                feedback.reportError(error)

        for result in self._resultsOf(results, feedback):
            feature = QgsFeature(routes.props.fields)
            if (geom := result.geometry) is not None:
                feature.setGeometry(geometry_from_shapely(geom))

            feature["id"] = result.id
            feature["subid"] = result.subid
            feature["length"] = result.length
            feature["duration"] = result.duration
            feature["timestamp"] = and_then(result.timestamp, datetime.isoformat)
            feature["error_code"] = result.error_code
            feature["error_message"] = result.error_message
            addFeature(routes, feature)

            for navid, prefix in enumerate(("departure", "arrival")):
                feature = QgsFeature(navigations.props.fields)
                if (geom := getattr(result, f"{prefix}_position")) is not None:
                    feature.setGeometry(geometry_from_shapely(geom))

                feature["id"] = result.id
                feature["subid"] = result.subid
                feature["navid"] = navid
                feature["placename"] = getattr(result, f"{prefix}_placename")
                feature["longitude"] = getattr(result, f"{prefix}_longitude")
                feature["latitude"] = getattr(result, f"{prefix}_latitude")
                # feature["datetime"] = and_then(
                #     getattr(result, f"{prefix}_time"), datetime.isoformat
                # )
                addFeature(navigations, feature)

        return {
            routes.name: routes.dest,
            navigations.name: navigations.dest,
        }


class CasaGeoToolsRoutesViaAlgorithm(CasaGeoToolsProcessingAlgorithm):
    __tr = TrMethod()

    INPUT = "INPUT"
    SEQUENCE_EXPRESSION = "SEQUENCE_EXPRESSION"

    OUTPUT_ROUTES = "OUTPUT_ROUTES"

    @override
    def displayName(self) -> str:
        return self.__tr("Routes Via", "Algorithm")

    @override
    def name(self) -> str:
        return "routesvia"

    @override
    def shortDescription(self) -> str:
        return self.__tr("Calculate routes passing through a list of points.")

    @override
    def _initAlgorithm(self, configuration: dict[str | None, Any] | None) -> None:
        self.addParameter(
            QgsProcessingParameterFeatureSource(
                self.INPUT,
                self.__tr("Input layer"),
                [Qgis.ProcessingSourceType.VectorPoint],
            )
        )

        self.addParameter(
            QgsProcessingParameterExpression(
                self.SEQUENCE_EXPRESSION,
                self.__tr("Sequence expression"),
                parentLayerParameterName=self.INPUT,
            )
        )

        self.addParameter(
            QgsProcessingParameterFeatureSink(
                self.OUTPUT_ROUTES,
                self.__tr("Calculated routes"),
                Qgis.ProcessingSourceType.VectorLine,
            )
        )

    @override
    def _convertInputGeometries(
        self,
        parameters: dict[str | None, Any],
        context: QgsProcessingContext,
        feedback: QgsProcessingFeedback,
    ) -> "DataFrame":
        from pandas import DataFrame

        source = self._getSource(self.INPUT, parameters, context)
        sequence_expression = self.parameterAsExpression(
            parameters,
            self.SEQUENCE_EXPRESSION,
            context,
        )

        request = self._featureRequest(context, feedback)
        request.addOrderBy(sequence_expression)

        data = [
            {
                "id": feature.id(),
                "position": geometry_as_shapely(feature.geometry()),
            }
            for feature in features_of(source, request)
        ]

        if len(data) > 2:
            feedback.pushWarning(
                self.__tr(
                    "The input layer contains intermediate waypoints. "
                    "Routing with intermediate waypoints is not implemented yet and these waypoints will be ignored."
                )
            )

        return DataFrame(data)

    @override
    def _calculateResultsMessage(self) -> str:
        return self.__tr("Calculating routes")

    @override
    def _calculateResults(
        self,
        parameters: dict[str | None, Any],
        context: QgsProcessingContext,
        feedback: QgsProcessingFeedback,
        queries: "DataFrame",
    ) -> "GeoDataFrame":
        import casageo.spatial
        from casageo.tools import CasaGeoError

        client = self.plugin.casaGeoClient(feedback)
        defaults = {}

        try:
            return casageo.spatial.routes(client, queries, defaults)
        except CasaGeoError as err:
            raise QgsProcessingException(str(err)) from err

    @override
    def _writeOutputGeometries(
        self,
        parameters: dict[str | None, Any],
        context: QgsProcessingContext,
        feedback: QgsProcessingFeedback,
        results: "DataFrame",
    ) -> dict[str, str]:
        """Convert results to features and write them to the feature sink."""

        fields = QgsFields([
            QgsField("id", QMetaType.Type.Int),
            QgsField("subid", QMetaType.Type.Int),
            QgsField("length", QMetaType.Type.Double),
            QgsField("duration", QMetaType.Type.Double),
            QgsField("timestamp", QMetaType.Type.QDateTime),
            # QgsField("error_code", QMetaType.Type.QString),
            # QgsField("error_message", QMetaType.Type.QString),
        ])

        sink, dest_id = self.parameterAsSink(
            parameters,
            self.OUTPUT_ROUTES,
            context,
            fields,
            # TODO: Make this a MultiLineStringZM with elevation and time datapoints.
            Qgis.WkbType.MultiLineString,
            self.HERE_CRS,
        )
        if sink is None:
            raise QgsProcessingException(
                self.invalidSinkError(parameters, self.OUTPUT_ROUTES)
            )

        for result in self._resultsOf(results, feedback):
            feature = QgsFeature(fields)
            and_then(result.geometry, geometry_from_shapely, feature.setGeometry)
            feature["id"] = result.id
            feature["subid"] = result.subid
            feature["length"] = result.length
            feature["duration"] = result.duration
            feature["timestamp"] = and_then(result.timestamp, datetime.isoformat)
            sink.addFeature(feature, QgsFeatureSink.Flag.FastInsert)

        return {self.OUTPUT_ROUTES: dest_id}
