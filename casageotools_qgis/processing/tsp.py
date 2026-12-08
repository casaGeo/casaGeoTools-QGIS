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
from itertools import batched
from typing import TYPE_CHECKING, Any, override

from qgis.core import (
    Qgis,
    QgsFeature,
    QgsFeatureSink,
    QgsField,
    QgsProcessingAlgorithm,
    QgsProcessingContext,
    QgsProcessingException,
    QgsProcessingFeedback,
    QgsProcessingParameterBoolean,
    QgsProcessingParameterDateTime,
    QgsProcessingParameterEnum,
    QgsProcessingParameterFeatureSink,
    QgsProcessingParameterFeatureSource,
    QgsProcessingParameterField,
    QgsProcessingParameterMatrix,
    QgsProcessingParameterNumber,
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


class CasaGeoToolsTspAlgorithm(CasaGeoToolsProcessingAlgorithm):
    __tr = TrMethod()

    INPUT_WAYPOINTS = "INPUT_WAYPOINTS"

    NAME_FIELD = "NAME_FIELD"
    COURSE_FIELD = "COURSE_FIELD"
    BEFORE_FIELD = "BEFORE_FIELD"
    APPOINTMENT_TIME_FIELD = "APPOINTMENT_TIME_FIELD"
    SERVICE_TIME_FIELD = "SERVICE_TIME_FIELD"
    INTERRUPTIBLE_FIELD = "INTERRUPTIBLE_FIELD"

    REQUEST_ID = "REQUEST_ID"
    ORIGIN = "ORIGIN"
    DESTINATION = "DESTINATION"
    CLUSTERING = "CLUSTERING"
    BREAK_TIMES = "BREAK_TIMES"
    REST_SCHEDULE = "REST_SCHEDULE"
    TRANSPORT_MODE = "TRANSPORT_MODE"
    ROUTING_MODE = "ROUTING_MODE"
    OPTIMIZATION_TARGET = "OPTIMIZATION_TARGET"
    DEPARTURE_TIME = "DEPARTURE_TIME"
    TRAFFIC = "TRAFFIC"
    AVOID_FEATURES = "AVOID_FEATURES"
    EXCLUDE_COUNTRIES = "EXCLUDE_COUNTRIES"

    OUTPUT_WAYPOINTS = "OUTPUT_WAYPOINTS"

    @override
    def displayName(self) -> str:
        return self.__tr("casaGeoTSP", "Algorithm")

    @override
    def name(self) -> str:
        return "tsp"

    @override
    def _initAlgorithm(self, configuration: dict[str | None, Any] | None) -> None:
        from casageo.logistics import (
            DEFAULT_TSP_OPTIMIZATION_TARGET,
            DEFAULT_TSP_ROUTING_MODE,
            DEFAULT_TSP_TRANSPORT_MODE,
            RoutingMode,
            TransportMode,
            TspAvoidableFeature,
            TspClusteringMode,
            TspOptimizationTarget,
        )

        translations = self.plugin.translations
        trTspClusteringMode = translations.translateClusteringMode
        trTransportMode = translations.translateTransportMode
        trRoutingMode = translations.translateRoutingMode
        trTspOptimizationTarget = translations.translateOptimizationTarget
        trTspAvoidableFeature = translations.translateAvoidableFeature

        self._addParameter(
            QgsProcessingParameterFeatureSource(
                self.INPUT_WAYPOINTS,
                self.__tr("Waypoints", "Input Layer"),
                [Qgis.ProcessingSourceType.VectorPoint],
            )
        )

        self._addParameter(
            QgsProcessingParameterField(
                self.NAME_FIELD,
                self.__tr("Name field", "Parameter"),
                parentLayerParameterName=self.INPUT_WAYPOINTS,
                type=Qgis.ProcessingFieldParameterDataType.String,
            )
        )

        self._addParameter(
            QgsProcessingParameterField(
                self.COURSE_FIELD,
                self.__tr("Course field", "Parameter"),
                parentLayerParameterName=self.INPUT_WAYPOINTS,
                type=Qgis.ProcessingFieldParameterDataType.Numeric,
                optional=True,
            )
        )

        self._addParameter(
            QgsProcessingParameterField(
                self.BEFORE_FIELD,
                self.__tr("Before field", "Parameter"),
                parentLayerParameterName=self.INPUT_WAYPOINTS,
                type=Qgis.ProcessingFieldParameterDataType.String,
                optional=True,
            )
        )

        self._addParameter(
            QgsProcessingParameterField(
                self.APPOINTMENT_TIME_FIELD,
                self.__tr("Appointment time field", "Parameter"),
                parentLayerParameterName=self.INPUT_WAYPOINTS,
                type=Qgis.ProcessingFieldParameterDataType.DateTime,
                optional=True,
            )
        )

        self._addParameter(
            QgsProcessingParameterField(
                self.SERVICE_TIME_FIELD,
                self.__tr("Service time field", "Parameter"),
                parentLayerParameterName=self.INPUT_WAYPOINTS,
                type=Qgis.ProcessingFieldParameterDataType.Numeric,
                optional=True,
            )
        )

        self._addParameter(
            QgsProcessingParameterField(
                self.INTERRUPTIBLE_FIELD,
                self.__tr("Interruptible field", "Parameter"),
                parentLayerParameterName=self.INPUT_WAYPOINTS,
                type=Qgis.ProcessingFieldParameterDataType.Boolean,
                optional=True,
            )
        )

        self._addParameter(
            QgsProcessingParameterNumber(
                self.REQUEST_ID,
                self.__tr("Request ID", "Parameter"),
                type=Qgis.ProcessingNumberParameterType.Integer,
                defaultValue=self.request_counter.value + 1,
                minValue=0,
            )
        )

        self._addParameter(
            QgsProcessingParameterString(
                self.ORIGIN,
                self.__tr("Origin waypoint", "Parameter"),
                optional=True,
            )
        )

        self._addParameter(
            QgsProcessingParameterString(
                self.DESTINATION,
                self.__tr("Destination waypoint", "Parameter"),
                optional=True,
            )
        )

        self._addParameter(
            QgsProcessingParameterEnum(
                self.CLUSTERING,
                self.__tr("Clustering", "Parameter"),
                options=map(trTspClusteringMode, TspClusteringMode),
                optional=True,
            )
        )

        self._addParameter(
            QgsProcessingParameterMatrix(
                self.BREAK_TIMES,
                self.__tr("Break times", "Parameter"),
                numberRows=0,
                headers=[
                    self.__tr("Start (date and time)"),
                    self.__tr("Duration (minutes)"),
                ],
                defaultValue=[],
                optional=True,
            )
        )

        self._addParameter(
            QgsProcessingParameterString(
                self.REST_SCHEDULE,
                self.__tr("Rest schedule", "Parameter"),
                optional=True,
            )
        )

        self._addParameter(
            QgsProcessingParameterEnum(
                self.TRANSPORT_MODE,
                self.__tr("Transport mode", "Parameter"),
                options=map(trTransportMode, TransportMode),
                defaultValue=trTransportMode(DEFAULT_TSP_TRANSPORT_MODE),
            )
        )

        self._addParameter(
            QgsProcessingParameterEnum(
                self.ROUTING_MODE,
                self.__tr("Routing mode", "Parameter"),
                options=map(trRoutingMode, RoutingMode),
                defaultValue=trRoutingMode(DEFAULT_TSP_ROUTING_MODE),
            )
        )

        self._addParameter(
            QgsProcessingParameterEnum(
                self.OPTIMIZATION_TARGET,
                self.__tr("Optimization target", "Parameter"),
                options=map(trTspOptimizationTarget, TspOptimizationTarget),
                defaultValue=trTspOptimizationTarget(DEFAULT_TSP_OPTIMIZATION_TARGET),
            )
        )

        self._addParameter(
            QgsProcessingParameterDateTime(
                self.DEPARTURE_TIME,
                self.__tr("Departure time", "Parameter"),
                optional=True,
            )
        )

        self._addParameter(
            QgsProcessingParameterBoolean(
                self.TRAFFIC,
                self.__tr("Traffic enabled", "Parameter"),
                defaultValue=False,
            )
        )

        self._addParameter(
            QgsProcessingParameterEnum(
                self.AVOID_FEATURES,
                self.__tr("Avoid features", "Parameter"),
                options=map(trTspAvoidableFeature, TspAvoidableFeature),
                allowMultiple=True,
                optional=True,
            )
        )

        self._addParameter(
            QgsProcessingParameterString(
                self.EXCLUDE_COUNTRIES,
                self.__tr("Exclude countries (separated by commas)", "Parameter"),
                optional=True,
            )
        )

        self._addParameter(
            QgsProcessingParameterFeatureSink(
                self.OUTPUT_WAYPOINTS,
                self.__tr("Ordered waypoints", "Output Layer"),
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
            case self.OUTPUT_WAYPOINTS:
                props = QgsProcessingAlgorithm.VectorProperties()
                props.availability = Qgis.ProcessingPropertyAvailability.Available
                props.crs = self.HERE_CRS
                props.wkbType = Qgis.WkbType.Point
                props.fields.append([
                    QgsField("id", QMetaType.Type.Int),
                    QgsField("subid", QMetaType.Type.Int),
                    QgsField("clusterid", QMetaType.Type.Int),
                    QgsField("name", QMetaType.Type.QString),
                    QgsField("longitude", QMetaType.Type.Double),
                    QgsField("latitude", QMetaType.Type.Double),
                    QgsField("arrival_time", QMetaType.Type.QDateTime),
                    QgsField("departure_time", QMetaType.Type.QDateTime),
                    QgsField("travel_distance", QMetaType.Type.Double),
                    QgsField("travel_duration", QMetaType.Type.Double),
                    QgsField("travel_breaktime", QMetaType.Type.Double),
                    QgsField("travel_resttime", QMetaType.Type.Double),
                    QgsField("travel_waittime", QMetaType.Type.Double),
                    QgsField("travel_warning_codes", QMetaType.Type.QStringList),
                    QgsField("travel_warning_messages", QMetaType.Type.QStringList),
                    QgsField("timestamp", QMetaType.Type.QDateTime),
                    QgsField("error_code", QMetaType.Type.QString),
                    QgsField("error_message", QMetaType.Type.QString),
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
        from pandas import DataFrame

        def getString(name: str, /) -> str:
            return self.parameterAsString(parameters, name, context)

        source = self._getSource(self.INPUT_WAYPOINTS, parameters, context)
        fields = [
            name_field := getString(self.NAME_FIELD),
            course_field := getString(self.COURSE_FIELD),
            before_field := getString(self.BEFORE_FIELD),
            appointment_time_field := getString(self.APPOINTMENT_TIME_FIELD),
            service_time_field := getString(self.SERVICE_TIME_FIELD),
            interruptible_field := getString(self.INTERRUPTIBLE_FIELD),
        ]

        request = self._featureRequest(context, feedback)
        request.setSubsetOfAttributes((f for f in fields if f), source.fields())

        data = []
        for feature in features_of(source, request):
            data.append(row := {})
            row["name"] = feature[name_field]
            row["position"] = geometry_as_shapely(feature.geometry())
            # TODO: streetposition support
            if f := course_field:
                row["course"] = feature[f]
            if f := before_field:
                row["before"] = feature[f]
            if f := appointment_time_field:
                row["appointment_time"] = feature[f]
            if f := service_time_field:
                row["service_time"] = feature[f]
            if f := interruptible_field:
                row["interruptible"] = feature[f]

        return DataFrame(data)

    @override
    def _calculateResultsMessage(self) -> str:
        return self.__tr("Solving TSP")

    @override
    def _calculateResults(
        self,
        parameters: dict[str | None, Any],
        context: QgsProcessingContext,
        feedback: QgsProcessingFeedback,
        queries: "DataFrame",
    ) -> "GeoDataFrame":
        import casageo.logistics
        from casageo.logistics import (
            RoutingMode,
            TransportMode,
            TspAvoidableFeature,
            TspOptimizationTarget,
        )
        from casageo.tools import CasaGeoError

        TRANSPORT_MODES = list(TransportMode)
        ROUTING_MODES = list(RoutingMode)
        OPTIMIZATION_TARGETS = list(TspOptimizationTarget)
        AVOIDABLE_FEATURES = list(TspAvoidableFeature)

        client = self.plugin.casaGeoClient(feedback)

        request_id = self.parameterAsInt(parameters, self.REQUEST_ID, context)
        origin = self.parameterAsString(parameters, self.ORIGIN, context)
        destination = self.parameterAsString(parameters, self.DESTINATION, context)
        break_times = self.parameterAsMatrix(parameters, self.BREAK_TIMES, context)
        rest_schedule = self.parameterAsString(parameters, self.REST_SCHEDULE, context)
        transport_mode_index = self.parameterAsEnum(
            parameters, self.TRANSPORT_MODE, context
        )
        routing_mode_index = self.parameterAsEnum(
            parameters, self.ROUTING_MODE, context
        )
        optimization_target_index = self.parameterAsEnum(
            parameters, self.OPTIMIZATION_TARGET, context
        )
        departure_time = self.parameterAsDateTime(
            parameters, self.DEPARTURE_TIME, context
        )
        traffic_enabled = self.parameterAsBool(parameters, self.TRAFFIC, context)
        avoid_features_indices = self.parameterAsEnums(
            parameters, self.AVOID_FEATURES, context
        )
        exclude_countries = self.parameterAsString(
            parameters, self.EXCLUDE_COUNTRIES, context
        )

        try:
            return casageo.logistics.tsp(
                client,
                queries,
                origin=origin or None,
                destination=destination or None,
                break_times=[
                    (datetime.fromisoformat(start), float(duration))
                    for start, duration in batched(break_times, 2, strict=True)
                ],
                rest_schedule=rest_schedule or None,
                transport_mode=TRANSPORT_MODES[transport_mode_index],
                routing_mode=ROUTING_MODES[routing_mode_index],
                optimize=OPTIMIZATION_TARGETS[optimization_target_index],
                departure_time=isodatetime(departure_time),
                traffic=traffic_enabled,
                avoid_features=[AVOIDABLE_FEATURES[i] for i in avoid_features_indices],
                exclude_countries=exclude_countries,
                with_coordinates=True,
                with_id=request_id,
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

        waypoints = self._getSink(self.OUTPUT_WAYPOINTS, parameters, context)

        def addFeature(
            output: ProcessingFeatureSinkDefinition, feature: QgsFeature
        ) -> None:
            if not output.sink.addFeature(feature, QgsFeatureSink.Flag.FastInsert):
                error = self.writeFeatureError(output.sink, parameters, output.name)
                feedback.reportError(error)

        for result in self._resultsOf(results, feedback):
            feature = QgsFeature(waypoints.props.fields)
            if (geom := result.position) is not None:
                feature.setGeometry(geometry_from_shapely(geom))

            feature["id"] = result.id
            feature["subid"] = result.subid
            feature["clusterid"] = result.clusterid
            feature["name"] = result.name
            feature["longitude"] = result.position_longitude
            feature["latitude"] = result.position_latitude
            feature["arrival_time"] = and_then(result.arrival_time, datetime.isoformat)
            feature["departure_time"] = and_then(
                result.departure_time, datetime.isoformat
            )
            feature["travel_distance"] = result.travel_distance
            feature["travel_duration"] = result.travel_duration
            feature["travel_breaktime"] = result.travel_breaktime
            feature["travel_resttime"] = result.travel_resttime
            feature["travel_waittime"] = result.travel_waittime
            feature["travel_warning_codes"] = result.travel_warning_codes
            feature["travel_warning_messages"] = result.travel_warning_messages
            feature["timestamp"] = and_then(
                # Not implemented in casaGeoTools 1.1.0
                getattr(result, "timestamp", None),
                datetime.isoformat,
            )
            feature["error_code"] = result.error_code
            feature["error_message"] = result.error_message
            addFeature(waypoints, feature)

        return {
            waypoints.name: waypoints.dest,
        }
