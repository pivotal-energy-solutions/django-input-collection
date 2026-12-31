"""Date and datetime answers through the schema and collector APIs."""

import datetime
import json

from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from ..collection import collectors, methods
from ..encoders import CollectionSpecificationJSONEncoder
from ..schema.builder import CollectionRequestBuilder
from ..schema.exporter import CollectionRequestExporter
from ..schema.serializers import CollectionSchemaSerializer


def schema(kind, **extra):
    question = {"measure_id": "visit", "text": "Visit", "type": kind, **extra}
    return {
        "version": "1.0",
        "name": "Visits",
        "sections": [{"name": "S", "questions": [question]}],
    }


class DateMethodTests(TestCase):
    def test_schema_round_trip(self):
        for kind in ("date", "datetime"):
            with self.subTest(kind=kind):
                serializer = CollectionSchemaSerializer(
                    data=schema(kind, constraints={"min_date": "2024-02-29"})
                )
                self.assertTrue(serializer.is_valid(), serializer.errors)
                request = CollectionRequestBuilder().build(serializer.validated_data)
                exported = CollectionRequestExporter().export(request)
                question = exported["sections"][0]["questions"][0]
                self.assertEqual(question["type"], kind)
                self.assertEqual(question["constraints"], {"min_date": "2024-02-29"})

    def test_datetime_rejects_numeric_constraints(self):
        serializer = CollectionSchemaSerializer(data=schema("datetime", constraints={"min": 1}))
        self.assertFalse(serializer.is_valid())
        self.assertIn("constraints", serializer.errors["sections"][0]["questions"][0])

    def test_date_and_datetime_answers(self):
        self.assertEqual(methods.DateMethod().clean_input("2024-02-29"), datetime.date(2024, 2, 29))
        value = "2024-02-29T09:30:00+05:30"
        cleaned = methods.DateTimeMethod().clean_input(value)
        self.assertEqual(cleaned.isoformat(), value)
        self.assertEqual(methods.DateTimeMethod().clean_input(cleaned), cleaned)

    def test_naive_datetime_uses_the_current_timezone(self):
        with timezone.override("Asia/Tokyo"):
            value = methods.DateTimeMethod().clean_input("2024-02-29T09:30")
            self.assertEqual(value.isoformat(), "2024-02-29T09:30:00+09:00")

    def test_naive_datetime_without_timezone_support(self):
        with self.settings(USE_TZ=False):
            value = methods.DateTimeMethod().clean_input("2024-02-29T09:30")
            self.assertEqual(value, datetime.datetime(2024, 2, 29, 9, 30))

    def test_invalid_answers_raise_validation_errors(self):
        for method in (methods.DateMethod(), methods.DateTimeMethod()):
            for invalid in ("2023-02-29", "not a date", 7, None):
                with self.subTest(method=method.data_type, value=invalid):
                    with self.assertRaises(ValidationError):
                        method.clean(invalid)
                    with self.assertRaises(ValidationError):
                        method.clean_input(invalid)

    def test_collector_cleans_and_serializes_each_field(self):
        class VisitCollector(collectors.Collector):
            type_methods = {"date": methods.DateMethod, "datetime": methods.DateTimeMethod}

        for kind, raw, expected in [
            ("date", "2024-02-29", datetime.date(2024, 2, 29)),
            (
                "datetime",
                "2024-02-29T09:30Z",
                datetime.datetime(2024, 2, 29, 9, 30, tzinfo=datetime.UTC),
            ),
        ]:
            with self.subTest(kind=kind):
                request = CollectionRequestBuilder().build(schema(kind))
                instrument = request.collectioninstrument_set.get()
                collector = VisitCollector(request)
                cleaned = collector.clean_input(instrument, raw)
                self.assertEqual(cleaned, expected)
                answer = collector.store(instrument, cleaned)
                answer.refresh_from_db()
                self.assertEqual(collector.clean_input(instrument, answer.data), expected)
                with self.assertRaises(ValidationError):
                    collector.clean_input(instrument, "2023-02-29")
                info = collector.get_method(instrument).serialize(instrument=instrument)
                spec = json.loads(json.dumps(info, cls=CollectionSpecificationJSONEncoder))
                self.assertEqual(spec["meta"]["data_type"], kind)
                self.assertIsInstance(spec["input_formats"], list)
