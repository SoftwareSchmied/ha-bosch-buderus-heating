"""Schemas the K40 and K30 Open Web API catalogs share.

Rebuild with scripts/update_local_api_catalog.py. Adapted from Bosch Thermotechnik
GmbH (2026), Apache-2.0; see LICENSE and NOTICE in this directory.
Descriptions and examples are omitted. Imported only by
_spec_catalog.load_web_catalog, in the import executor.
"""

from typing import Any

SOURCE_COMMIT = "9b278213c8bdde530615a903338874babcdb5d71"

SCHEMAS: dict[str, Any] = {
    "BaseResource": {
        "type": "object",
        "required": ["id", "type", "writeable"],
        "properties": {
            "id": {"type": "string"},
            "type": {"type": "string"},
            "writeable": {"type": "integer", "enum": [0, 1]},
            "recordable": {"type": "integer", "enum": [0, 1]},
        },
    },
    "Reference": {
        "type": "object",
        "additionalProperties": False,
        "required": ["id", "uri"],
        "properties": {"id": {"type": "string"}, "uri": {"type": "string"}},
    },
    "RefEnum": {
        "type": "object",
        "required": ["id", "type", "references"],
        "properties": {
            "id": {"type": "string"},
            "type": {"type": "string", "enum": ["refEnum"]},
            "references": {
                "type": "array",
                "items": {"$ref": "#/components/schemas/Reference"},
            },
        },
    },
    "StringValue": {
        "allOf": [
            {"$ref": "#/components/schemas/BaseResource"},
            {
                "type": "object",
                "required": ["value"],
                "properties": {
                    "type": {"enum": ["stringValue"]},
                    "value": {"type": "string"},
                    "allowedValues": {"type": "array", "items": {"type": "string"}},
                },
            },
        ]
    },
    "ReadableResource": {
        "type": "object",
        "properties": {"writeable": {"type": "integer", "enum": [0]}},
    },
    "FloatValue": {
        "allOf": [
            {"$ref": "#/components/schemas/BaseResource"},
            {
                "type": "object",
                "required": ["value"],
                "properties": {
                    "type": {"enum": ["floatValue"]},
                    "value": {"type": "number", "format": "float"},
                    "unitOfMeasure": {"type": "string"},
                    "minValue": {"type": "number", "format": "float"},
                    "maxValue": {"type": "number", "format": "float"},
                    "state": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "additionalProperties": {"type": "number"},
                        },
                    },
                    "stepSize": {"type": "number", "format": "float"},
                    "valueConfig": {
                        "type": "array",
                        "items": {
                            "required": ["referenceSensor"],
                            "properties": {"referenceSensor": {"type": "string"}},
                        },
                    },
                },
            },
        ]
    },
    "WriteableResource": {
        "type": "object",
        "properties": {"writeable": {"type": "integer", "enum": [1]}},
    },
    "InclusionWhitelist": {
        "allOf": [
            {"$ref": "#/components/schemas/BaseResource"},
            {
                "type": "object",
                "required": ["value"],
                "properties": {
                    "type": {"enum": ["inclusionWhitelist"]},
                    "value": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "required": [
                                "assignedHC",
                                "actualDevices",
                                "maxSupportedDevices",
                                "sgtinPattern",
                            ],
                            "properties": {
                                "assignedHC": {"type": "string"},
                                "actualDevices": {"type": "integer"},
                                "maxSupportedDevices": {"type": "integer"},
                                "sgtinPattern": {
                                    "type": "array",
                                    "items": {
                                        "type": "object",
                                        "required": ["type", "pattern"],
                                        "properties": {
                                            "type": {"type": "string"},
                                            "pattern": {"type": "string"},
                                        },
                                    },
                                },
                            },
                        },
                    },
                },
            },
        ]
    },
    "StringConfig": {
        "type": "object",
        "required": ["charset", "codingType", "maxLength"],
        "properties": {
            "charset": {"type": "string"},
            "codingType": {"type": "string"},
            "maxLength": {"type": "integer"},
        },
    },
    "BinaryStringValue": {
        "allOf": [
            {"$ref": "#/components/schemas/StringValue"},
            {
                "type": "object",
                "properties": {"value": {"type": "string", "enum": ["on", "off"]}},
            },
        ]
    },
    "ProcessStringValue": {
        "allOf": [
            {"$ref": "#/components/schemas/StringValue"},
            {
                "type": "object",
                "properties": {"value": {"type": "string", "enum": ["start", "stop"]}},
            },
        ]
    },
    "CustomNameStringValue": {
        "allOf": [
            {"$ref": "#/components/schemas/StringValue"},
            {
                "type": "object",
                "required": ["valueConfig"],
                "properties": {
                    "value": {"type": "string"},
                    "valueConfig": {"$ref": "#/components/schemas/StringConfig"},
                },
            },
        ]
    },
    "IntegerValue": {
        "allOf": [
            {"$ref": "#/components/schemas/BaseResource"},
            {
                "type": "object",
                "required": ["value"],
                "properties": {
                    "type": {"enum": ["integerValue"]},
                    "value": {"type": "integer"},
                    "unitOfMeasure": {"type": "string"},
                    "minValue": {"type": "integer"},
                    "maxValue": {"type": "integer"},
                    "stepSize": {"type": "integer"},
                    "state": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "additionalProperties": {"type": "integer"},
                        },
                    },
                },
            },
        ]
    },
    "Query": {
        "allOf": [
            {"$ref": "#/components/schemas/BaseResource"},
            {
                "type": "object",
                "required": ["references"],
                "properties": {
                    "type": {"enum": ["query"]},
                    "references": {"type": "array", "items": {"type": "object"}},
                },
            },
        ]
    },
    "TimezoneStringValue": {
        "allOf": [
            {"$ref": "#/components/schemas/StringValue"},
            {"type": "object", "properties": {"value": {"type": "string"}}},
        ]
    },
    "ApList": {
        "allOf": [
            {"$ref": "#/components/schemas/BaseResource"},
            {
                "type": "object",
                "required": ["values"],
                "properties": {
                    "type": {"enum": ["apList"]},
                    "values": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "additionalProperties": False,
                            "required": ["ssid", "strength", "secType"],
                            "properties": {
                                "ssid": {"type": "string"},
                                "strength": {"type": "string"},
                                "secType": {"type": "string"},
                            },
                        },
                    },
                },
            },
        ]
    },
    "ArrayData": {
        "allOf": [
            {"$ref": "#/components/schemas/BaseResource"},
            {
                "type": "object",
                "required": ["values"],
                "properties": {
                    "type": {"enum": ["arrayData"]},
                    "values": {"type": "array", "items": {"type": "string"}},
                    "allowedValues": {"type": "array", "items": {"type": "string"}},
                },
            },
        ]
    },
    "EmonValue": {
        "allOf": [
            {"$ref": "#/components/schemas/BaseResource"},
            {
                "type": "object",
                "required": ["values"],
                "properties": {
                    "type": {"enum": ["emonValue"]},
                    "unit": {"type": "string"},
                    "values": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "maxProperties": 1,
                            "properties": {
                                "outputProduced": {"type": "number"},
                                "eheater": {"type": "number"},
                                "compressor": {"type": "number"},
                                "solar": {"type": "number"},
                                "burner": {"type": "number"},
                                "electricity": {"type": "number"},
                                "ventilation": {"type": "number"},
                                "ventilationHeatRecovered": {"type": "number"},
                                "ch": {"type": "number"},
                                "dhw": {"type": "number"},
                                "pool": {"type": "number"},
                                "cooling": {"type": "number"},
                                "total": {"type": "number"},
                            },
                        },
                    },
                },
            },
        ]
    },
    "ConfigData": {
        "allOf": [
            {"$ref": "#/components/schemas/BaseResource"},
            {
                "type": "object",
                "required": ["values"],
                "properties": {
                    "type": {"enum": ["configData"]},
                    "values": {"type": "object"},
                },
            },
        ]
    },
    "ErrorList": {
        "allOf": [
            {"$ref": "#/components/schemas/BaseResource"},
            {
                "type": "object",
                "required": ["values"],
                "properties": {
                    "type": {"enum": ["errorList"]},
                    "values": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "additionalProperties": False,
                            "required": ["dcd", "ccd", "orig", "dlv", "fc"],
                            "properties": {
                                "dcd": {"type": "string"},
                                "ccd": {"type": "number"},
                                "orig": {"type": "string"},
                                "dlv": {"type": "string"},
                                "fc": {"type": "string"},
                            },
                        },
                    },
                },
            },
        ]
    },
    "RecordingSampleRate": {"type": "string", "enum": ["PT1H", "P1D", "P1M", "all"]},
    "RecordingStartDate": {"type": "string", "format": "date"},
    "RecordingEndDate": {"type": "string", "format": "date"},
    "yRecordingExtended": {
        "allOf": [
            {"$ref": "#/components/schemas/BaseResource"},
            {
                "type": "object",
                "required": ["recordedResource", "recordingType", "values"],
                "properties": {
                    "type": {"enum": ["yRecordingExtended"]},
                    "unitOfMeasure": {"type": "string"},
                    "recordedResource": {
                        "type": "object",
                        "required": ["id", "uri"],
                        "properties": {
                            "id": {"type": "string"},
                            "uri": {"type": "string"},
                        },
                    },
                    "recordingType": {"type": "string", "enum": ["actual"]},
                    "values": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "required": [
                                "sampleRate",
                                "startTime",
                                "endTime",
                                "recording",
                            ],
                            "properties": {
                                "sampleRate": {
                                    "type": "string",
                                    "enum": ["PT1H", "P1D", "P1M"],
                                },
                                "startTime": {"type": "string", "format": "date-time"},
                                "endTime": {"type": "string", "format": "date-time"},
                                "recording": {
                                    "type": "array",
                                    "items": {
                                        "type": "object",
                                        "required": ["y", "c"],
                                        "properties": {
                                            "y": {"type": "number"},
                                            "c": {"type": "number"},
                                        },
                                    },
                                },
                            },
                        },
                    },
                },
            },
        ]
    },
    "SystemBasicInfo": {
        "allOf": [
            {"$ref": "#/components/schemas/BaseResource"},
            {
                "type": "object",
                "required": ["status", "timeStamp", "gatewayId", "values"],
                "properties": {
                    "type": {"enum": ["systeminfo"]},
                    "status": {"type": "string"},
                    "timeStamp": {"type": "string", "pattern": "^(?:\\d{10})?$"},
                    "gatewayId": {"type": "string"},
                    "values": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "additionalProperties": False,
                            "required": ["Tok", "Id", "Ver"],
                            "properties": {
                                "Tok": {"type": "string"},
                                "Id": {"type": "string"},
                                "Ver": {"type": "string"},
                                "ModuleSerialNumber": {"type": "string"},
                                "ProductSerialNumber": {"type": "string"},
                                "ModuleHwIdentStr": {"type": "string"},
                                "ProductName": {"type": "string"},
                            },
                        },
                    },
                },
            },
        ]
    },
    "DeviceErrors": {
        "allOf": [
            {"$ref": "#/components/schemas/BaseResource"},
            {
                "type": "object",
                "required": ["values"],
                "properties": {
                    "type": {"enum": ["deviceErrors"]},
                    "values": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "additionalProperties": False,
                            "required": [
                                "errorType",
                                "occurrenceId",
                                "value",
                                "allowedValues",
                            ],
                            "properties": {
                                "errorType": {"type": "string"},
                                "occurrenceId": {"type": "number"},
                                "value": {"type": "string"},
                                "allowedValues": {
                                    "type": "array",
                                    "items": {"type": "string"},
                                },
                            },
                        },
                    },
                },
            },
        ]
    },
    "VentilationExhaustFanLevelValues": {
        "allOf": [
            {"$ref": "#/components/schemas/StringValue"},
            {
                "type": "object",
                "properties": {
                    "value": {
                        "type": "string",
                        "enum": ["off", "min", "red", "nom", "max", "dem"],
                    },
                    "allowedValues": {"type": "array", "items": {"type": "string"}},
                },
            },
        ]
    },
    "Problem": {
        "type": "object",
        "properties": {
            "type": {"type": "string"},
            "title": {"type": "string"},
            "status": {"type": "integer"},
            "detail": {"type": "string"},
            "requestId": {"type": "string"},
        },
    },
}
