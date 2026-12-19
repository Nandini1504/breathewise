
"""DynamoDB service for station observations and ground predictions."""

import os
from typing import Any

import boto3
from boto3.dynamodb.conditions import Key


class DynamoDBService:
    def __init__(self):
        region = (
            os.getenv("AWS_REGION")
            or os.getenv("AWS_DEFAULT_REGION")
            or "ap-south-1"
        )

        self.dynamodb = boto3.resource(
            "dynamodb",
            region_name=region,
        )

        self.stations = self.dynamodb.Table(
            os.environ["STATIONS_TABLE"]
        )
        self.observations = self.dynamodb.Table(
            os.environ["OBSERVATIONS_TABLE"]
        )
        self.predictions = self.dynamodb.Table(
            os.environ["PREDICTIONS_TABLE"]
        )

    def save_station(self, station: dict[str, Any]):
        return self.stations.put_item(Item=station)

    def save_observation(self, observation: dict[str, Any]):
        return self.observations.put_item(Item=observation)

    def get_station_observations(
        self,
        station_id: str,
        limit: int = 100,
    ):
        return self.observations.query(
            KeyConditionExpression=Key("stationId").eq(station_id),
            ScanIndexForward=False,
            Limit=limit,
        ).get("Items", [])

    def save_prediction(self, prediction: dict[str, Any]):
        return self.predictions.put_item(Item=prediction)

    def get_ground_predictions(
        self,
        ground_id: str,
        limit: int = 100,
    ):
        return self.predictions.query(
            KeyConditionExpression=Key("groundId").eq(ground_id),
            ScanIndexForward=False,
            Limit=limit,
        ).get("Items", [])
    def check_connection(self):
        tables = [
            self.stations,
            self.observations,
            self.predictions,
        ]

        for table in tables:
            table.load()

        return {
            "connected": True,
            "tables": [
                table.name for table in tables
            ],
        }
        