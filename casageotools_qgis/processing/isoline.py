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
    QgsProcessingAlgorithm,
    QgsProcessingContext,
    QgsProcessingException,  # pyright: ignore[reportAttributeAccessIssue]
    QgsProcessingFeedback,
    QgsProcessingParameterBoolean,
    QgsProcessingParameterDateTime,
    QgsProcessingParameterEnum,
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


class CasaGeoToolsIsolineAlgorithm(CasaGeoToolsProcessingAlgorithm):
    __tr = TrMethod()

    class Mode(StrEnum):
        SINGLE = "single"
        BATCH = "batch"

    INPUT_LAYER = "INPUT_LAYER"

    REQUEST_ID = "REQUEST_ID"
    REQUEST_ID_FIELD = "REQUEST_ID_FIELD"

    LOCATION = "LOCATION"

    RANGES = "RANGES"
    RANGES_FIELD = "RANGES_FIELD"

    RANGES_UNIT = "RANGES_UNIT"
    RANGES_UNIT_FIELD = "RANGES_UNIT_FIELD"

    TRANSPORT_MODE = "TRANSPORT_MODE"
    TRANSPORT_MODE_FIELD = "TRANSPORT_MODE_FIELD"

    ROUTING_MODE = "ROUTING_MODE"
    ROUTING_MODE_FIELD = "ROUTING_MODE_FIELD"

    DIRECTION = "DIRECTION"
    DIRECTION_FIELD = "DIRECTION_FIELD"

    DATETIME = "DATETIME"
    DATETIME_FIELD = "DATETIME_FIELD"

    TRAFFIC = "TRAFFIC"
    TRAFFIC_FIELD = "TRAFFIC_FIELD"

    AVOID_FEATURES = "AVOID_FEATURES"
    AVOID_FEATURES_FIELD = "AVOID_FEATURES_FIELD"

    EXCLUDE_COUNTRIES = "EXCLUDE_COUNTRIES"
    EXCLUDE_COUNTRIES_FIELD = "EXCLUDE_COUNTRIES_FIELD"

    OUTPUT_ISOLINES = "OUTPUT_ISOLINES"
    OUTPUT_NAVIGATIONS = "OUTPUT_NAVIGATIONS"

    @override
    def displayName(self) -> str:
        match self.Mode(self.mode):
            case self.Mode.SINGLE:
                return self.__tr("casaGeoIsolines (Single Mode)", "Algorithm")
            case self.Mode.BATCH:
                return self.__tr("casaGeoIsolines (Batch Mode)", "Algorithm")

    @override
    def name(self) -> str:
        match self.Mode(self.mode):
            case self.Mode.SINGLE:
                return "isoline_single"
            case self.Mode.BATCH:
                return "isoline_batch"

    @override
    def shortDescription(self) -> str:
        return self.__tr("Calculates isolines around locations.")

    @override
    def shortHelpString(self) -> str:
        match self.Mode(self.mode):
            case self.Mode.SINGLE:
                return self.__tr(
                    "Enter the X and Y coordinates of a starting point, "
                    "or click the three-dot button (…) and select the point on the QGIS map. "
                    "casaGeoIsolines uses the HERE platform to calculate the area you can reach by car within a specified driving time or distance. "
                    "Coordinates in other reference systems are transformed to WGS 84 before processing."
                )
            case self.Mode.BATCH:
                return self.__tr(
                    "Select a point layer in QGIS. "
                    "For each point in the layer, "
                    "casaGeoIsolines uses the HERE platform to calculate the area reachable by car within a specified driving time or distance. "
                    "If the layer uses a different coordinate reference system, "
                    "its point coordinates are transformed to WGS 84 before processing."
                )

    @override
    def _initAlgorithm(self, configuration: dict[str | None, Any] | None) -> None:
        from casageo.spatial import (
            DEFAULT_DIRECTION,
            DEFAULT_RANGE_UNIT,
            DEFAULT_ROUTING_MODE,
            DEFAULT_TRANSPORT_MODE,
            AvoidableFeature,
            DirectionType,
            RangeUnit,
            RoutingMode,
            TransportMode,
        )

        translations = self.plugin.translations
        trRangeUnit = translations.translateRangeUnit
        trTransportMode = translations.translateTransportMode
        trRoutingMode = translations.translateRoutingMode
        trDirectionType = translations.translateDirectionType
        trAvoidableFeature = translations.translateAvoidableFeature

        self._addParameter(
            QgsProcessingParameterFeatureSource(
                self.INPUT_LAYER,
                self.__tr("Input layer", "Input Layer"),
                [Qgis.ProcessingSourceType.VectorPoint],
            ),
            modes={self.Mode.BATCH},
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
                self.__tr("Request ID (field)", "Parameter"),
                parentLayerParameterName=self.INPUT_LAYER,
                type=Qgis.ProcessingFieldParameterDataType.Numeric,
                optional=True,
            ),
            modes={self.Mode.BATCH},
        )

        self._addParameter(
            QgsProcessingParameterPoint(
                self.LOCATION,
                self.__tr("Location coordinates", "Parameter"),
            ),
            modes={self.Mode.SINGLE},
        )

        # This could be converted into a QgsProcessingParameterMatrix.
        self._addParameter(
            QgsProcessingParameterString(
                self.RANGES,
                self.__tr("Ranges (separated by semicolons)", "Parameter"),
            )
        )
        self._addParameter(
            QgsProcessingParameterField(
                self.RANGES_FIELD,
                self.__tr("Ranges (field)", "Parameter"),
                parentLayerParameterName=self.INPUT_LAYER,
                type=Qgis.ProcessingFieldParameterDataType.Any,
                optional=True,
            ),
            modes={self.Mode.BATCH},
        )

        self._addParameter(
            QgsProcessingParameterEnum(
                self.RANGES_UNIT,
                self.__tr("Ranges unit", "Parameter"),
                options=map(trRangeUnit, RangeUnit),
                defaultValue=trRangeUnit(DEFAULT_RANGE_UNIT),
            )
        )
        self._addParameter(
            QgsProcessingParameterField(
                self.RANGES_UNIT_FIELD,
                self.__tr("Ranges unit (field)", "Parameter"),
                parentLayerParameterName=self.INPUT_LAYER,
                type=Qgis.ProcessingFieldParameterDataType.String,
                optional=True,
            ),
            modes={self.Mode.BATCH},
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
            modes={self.Mode.BATCH},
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
            modes={self.Mode.BATCH},
        )

        self._addParameter(
            QgsProcessingParameterEnum(
                self.DIRECTION,
                self.__tr("Direction", "Parameter"),
                options=map(trDirectionType, DirectionType),
                defaultValue=trDirectionType(DEFAULT_DIRECTION),
            )
        )
        self._addParameter(
            QgsProcessingParameterField(
                self.DIRECTION_FIELD,
                self.__tr("Direction (field)", "Parameter"),
                parentLayerParameterName=self.INPUT_LAYER,
                type=Qgis.ProcessingFieldParameterDataType.String,
                optional=True,
            ),
            modes={self.Mode.BATCH},
        )

        self._addParameter(
            QgsProcessingParameterDateTime(
                self.DATETIME,
                self.__tr("Time of departure/arrival", "Parameter"),
                optional=True,
            )
        )
        self._addParameter(
            QgsProcessingParameterField(
                self.DATETIME_FIELD,
                self.__tr("Time of departure/arrival (field)", "Parameter"),
                parentLayerParameterName=self.INPUT_LAYER,
                type=Qgis.ProcessingFieldParameterDataType.DateTime,
                optional=True,
            ),
            modes={self.Mode.BATCH},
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
            modes={self.Mode.BATCH},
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
            modes={self.Mode.BATCH},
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
            modes={self.Mode.BATCH},
        )

        self._addParameter(
            QgsProcessingParameterFeatureSink(
                self.OUTPUT_ISOLINES,
                self.__tr("Isolines", "Output Layer"),
                Qgis.ProcessingSourceType.VectorPolygon,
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
            case self.OUTPUT_ISOLINES:
                props = QgsProcessingAlgorithm.VectorProperties()
                props.availability = Qgis.ProcessingPropertyAvailability.Available
                props.crs = self.HERE_CRS
                props.wkbType = Qgis.WkbType.MultiPolygon
                props.fields.append([
                    QgsField("id", QMetaType.Type.Int),
                    QgsField("subid", QMetaType.Type.Int),
                    QgsField("rangetype", QMetaType.Type.QString),
                    QgsField("rangeunit", QMetaType.Type.QString),
                    QgsField("rangevalue", QMetaType.Type.Double),
                    QgsField("direction", QMetaType.Type.QString),
                    QgsField("location_placename", QMetaType.Type.QString),
                    QgsField("location_longitude", QMetaType.Type.Double),
                    QgsField("location_latitude", QMetaType.Type.Double),
                    # QgsField("location_datetime", QMetaType.Type.QDateTime),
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

    def _convertInputGeometriesSingle(
        self,
        parameters: dict[str | None, Any],
        context: QgsProcessingContext,
        feedback: QgsProcessingFeedback,
    ) -> "DataFrame":
        from pandas import DataFrame

        position = self._parameterAsTransformedPoint(
            self.LOCATION, self.HERE_CRS, parameters, context
        )

        return DataFrame([
            {
                "position_longitude": position.x(),
                "position_latitude": position.y(),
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
            ranges_field := getString(self.RANGES_FIELD),
            ranges_unit_field := getString(self.RANGES_UNIT_FIELD),
            transport_mode_field := getString(self.TRANSPORT_MODE_FIELD),
            routing_mode_field := getString(self.ROUTING_MODE_FIELD),
            direction_field := getString(self.DIRECTION_FIELD),
            datetime_field := getString(self.DATETIME_FIELD),
            traffic_field := getString(self.TRAFFIC_FIELD),
            avoid_features_field := getString(self.AVOID_FEATURES_FIELD),
            exclude_countries_field := getString(self.EXCLUDE_COUNTRIES_FIELD),
        ]

        request = self._featureRequest(context, feedback)
        request.setSubsetOfAttributes((f for f in fields if f), source.fields())

        data = []
        for feature in features_of(source, request):
            data.append(row := {})
            row["id"] = feature[f] if (f := request_id_field) else feature.id()
            row["position"] = geometry_as_shapely(feature.geometry())
            if f := ranges_field:
                row["ranges"] = [float(r) for r in feature[f].split(";")]
            if f := ranges_unit_field:
                row["ranges_unit"] = feature[f]
            if f := transport_mode_field:
                row["transport_mode"] = feature[f]
            if f := routing_mode_field:
                row["routing_mode"] = feature[f]
            if f := direction_field:
                row["direction"] = feature[f]
            if f := datetime_field:
                time = isodatetime(feature[f])
                row["departure_time"] = time
                row["arrival_time"] = time
            if f := traffic_field:
                row["traffic"] = feature[f]
            if f := avoid_features_field:
                row["avoid_features"] = feature[f]
            if f := exclude_countries_field:
                row["exclude_countries"] = feature[f]

        return DataFrame(data)

    @override
    def _calculateResultsMessage(self) -> str:
        return self.__tr("Calculating isolines")

    @override
    def _calculateResults(
        self,
        parameters: dict[str | None, Any],
        context: QgsProcessingContext,
        feedback: QgsProcessingFeedback,
        queries: "DataFrame",
    ) -> "GeoDataFrame":
        """Calculate isolines using the casaGeoTools library."""
        import casageo.spatial
        from casageo.spatial import (
            AvoidableFeature,
            DirectionType,
            RangeUnit,
            RoutingMode,
            TransportMode,
        )
        from casageo.tools import CasaGeoError

        AVOIDABLE_FEATURES = list(AvoidableFeature)
        DIRECTION_TYPES = list(DirectionType)
        RANGE_UNITS = list(RangeUnit)
        ROUTING_MODES = list(RoutingMode)
        TRANSPORT_MODES = list(TransportMode)

        client = self.plugin.casaGeoClient(feedback)

        ranges = self.parameterAsString(parameters, self.RANGES, context).split(";")
        ranges_unit_index = self.parameterAsEnum(parameters, self.RANGES_UNIT, context)
        transport_index = self.parameterAsEnum(parameters, self.TRANSPORT_MODE, context)
        routing_index = self.parameterAsEnum(parameters, self.ROUTING_MODE, context)
        direction_index = self.parameterAsEnum(parameters, self.DIRECTION, context)
        date_and_time = self.parameterAsDateTime(parameters, self.DATETIME, context)
        traffic_enabled = self.parameterAsBool(parameters, self.TRAFFIC, context)
        avoid_features_indices = self.parameterAsEnums(
            parameters, self.AVOID_FEATURES, context
        )
        exclude_countries = self.parameterAsString(
            parameters, self.EXCLUDE_COUNTRIES, context
        )

        defaults = {
            "ranges": [float(r) for r in ranges],
            "ranges_unit": RANGE_UNITS[ranges_unit_index],
            "transport_mode": TRANSPORT_MODES[transport_index],
            "routing_mode": ROUTING_MODES[routing_index],
            "direction": DIRECTION_TYPES[direction_index],
            "departure_time": isodatetime(date_and_time),
            "arrival_time": isodatetime(date_and_time),
            "traffic": traffic_enabled,
            "avoid_features": [AVOIDABLE_FEATURES[i] for i in avoid_features_indices],
            "exclude_countries": exclude_countries,
        }

        try:
            return casageo.spatial.isoline(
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

        from casageo.spatial import DirectionType

        isolines = self._getSink(self.OUTPUT_ISOLINES, parameters, context)
        navigations = self._getSink(self.OUTPUT_NAVIGATIONS, parameters, context)

        def addFeature(
            output: ProcessingFeatureSinkDefinition, feature: QgsFeature
        ) -> None:
            if not output.sink.addFeature(feature, QgsFeatureSink.Flag.FastInsert):
                error = self.writeFeatureError(output.sink, parameters, output.name)
                feedback.reportError(error)

        def center(result: Any, key: str, /) -> Any:
            if result.direction == DirectionType.OUTGOING:
                return getattr(result, f"departure_{key}")
            if result.direction == DirectionType.INCOMING:
                return getattr(result, f"arrival_{key}")
            return None

        for result in self._resultsOf(results, feedback):
            feature = QgsFeature(isolines.props.fields)
            if (geom := result.geometry) is not None:
                feature.setGeometry(geometry_from_shapely(geom))

            feature["id"] = result.id
            feature["subid"] = result.subid
            feature["rangetype"] = result.rangetype
            feature["rangeunit"] = result.rangeunit
            feature["rangevalue"] = result.rangevalue
            feature["direction"] = result.direction
            feature["location_placename"] = center(result, "placename")
            feature["location_longitude"] = center(result, "longitude")
            feature["location_latitude"] = center(result, "latitude")
            # feature["location_datetime"] = and_then(center(result, "time"), datetime.isoformat)
            feature["timestamp"] = and_then(result.timestamp, datetime.isoformat)
            feature["error_code"] = result.error_code
            feature["error_message"] = result.error_message
            addFeature(isolines, feature)

            if result.subid > 0:
                continue

            feature = QgsFeature(navigations.props.fields)
            if (geom := center(result, "position")) is not None:
                feature.setGeometry(geometry_from_shapely(geom))

            feature["id"] = result.id
            feature["placename"] = center(result, "placename")
            feature["longitude"] = center(result, "longitude")
            feature["latitude"] = center(result, "latitude")
            # feature["datetime"] = and_then(center(result, "time"), datetime.isoformat)
            addFeature(navigations, feature)

        return {
            isolines.name: isolines.dest,
            navigations.name: navigations.dest,
        }
