"""serializers.py: Collection request JSON schema validation serializers"""

__author__ = "Steven Klass"
__date__ = "01/08/26 02:30 PM"
__copyright__ = "Copyright 2011-2026 Pivotal Energy Solutions. All rights reserved."
__credits__ = ["Steven Klass"]

import logging
from typing import Callable

from rest_framework import serializers

from ..collection.methods import EVIDENCE_KINDS, EVIDENCE_TYPE
from .items import iter_questions, iter_rules

log = logging.getLogger(__name__)


class ConditionValidatorRegistry:
    """
    Registry for condition validators that validate schema condition sources.

    Allows applications to register validators for custom condition types.

    Usage:
        @register_condition_validator('simulation')
        def validate_simulation_condition(source: str, values: list) -> tuple[bool, str | None]:
            '''Validate a simulation condition source and values.

            Returns:
                Tuple of (is_valid, error_message)
            '''
            registry_entry = SimulationConditionRegistry.get_by_slug(source)
            if not registry_entry:
                return False, f"Unknown simulation condition slug: '{source}'"

            for value in values:
                is_valid, error = registry_entry.validate_value(value)
                if not is_valid:
                    return False, error

            return True, None
    """

    _validators: dict[str, Callable[[str, list], tuple[bool, str | None]]] = {}

    @classmethod
    def register(
        cls,
        condition_type: str,
        validator: Callable[[str, list], tuple[bool, str | None]],
    ):
        """
        Register a validator for a condition type.

        Args:
            condition_type: The condition type (e.g., 'simulation')
            validator: Callable(source, values) -> (is_valid, error_message)
        """
        cls._validators[condition_type] = validator

    @classmethod
    def validate(cls, condition_type: str, source: str, values: list) -> tuple[bool, str | None]:
        """
        Validate a condition source and values.

        Args:
            condition_type: The condition type (e.g., 'instrument', 'simulation')
            source: The source identifier
            values: The match values

        Returns:
            Tuple of (is_valid, error_message or None)
        """
        # Built-in types: instrument sources are validated in ChecklistSchemaSerializer, bound
        # sources against their repeat group there too.
        if condition_type in ("instrument", "bound"):
            return True, None

        # Check registered validators
        validator = cls._validators.get(condition_type)
        if validator:
            return validator(source, values)

        # Unknown condition type - allow by default (validator can be added later)
        log.warning(f"No validator registered for condition type: {condition_type}")
        return True, None


def register_condition_validator(condition_type: str):
    """
    Decorator to register a condition validator.

    Usage:
        @register_condition_validator('simulation')
        def validate_simulation(source, values):
            ...
    """

    def decorator(func):
        ConditionValidatorRegistry.register(condition_type, func)
        return func

    return decorator


class TypeConstraintsSerializer(serializers.Serializer):
    """
    Type-specific constraints for question validation.

    Used differently based on question type:
    - integer/float: min, max
    - open: max_length
    - date/datetime: min_date, max_date (ISO format strings)
    - evidence: accept (photo, video, document)
    """

    # Numeric constraints (integer, float)
    min = serializers.FloatField(required=False, allow_null=True)
    max = serializers.FloatField(required=False, allow_null=True)

    # Text constraints (open)
    max_length = serializers.IntegerField(required=False, min_value=1, allow_null=True)

    # Date constraints (ISO format: YYYY-MM-DD)
    min_date = serializers.DateField(required=False, allow_null=True)
    max_date = serializers.DateField(required=False, allow_null=True)

    # Evidence (evidence): the kinds of file that answer it
    accept = serializers.ListField(
        child=serializers.ChoiceField(choices=EVIDENCE_KINDS), required=False, allow_empty=False
    )

    def validate(self, data):
        """Validate constraint combinations"""
        min_val = data.get("min")
        max_val = data.get("max")
        if min_val is not None and max_val is not None and min_val > max_val:
            raise serializers.ValidationError({"min": "min cannot be greater than max"})

        min_date = data.get("min_date")
        max_date = data.get("max_date")
        if min_date is not None and max_date is not None and min_date > max_date:
            raise serializers.ValidationError({"min_date": "min_date cannot be after max_date"})

        return data


class ResponseFlagsSerializer(serializers.Serializer):
    """Flags for a specific response choice"""

    comment_required = serializers.BooleanField(required=False, default=False)
    photo_required = serializers.BooleanField(required=False, default=False)
    document_required = serializers.BooleanField(required=False, default=False)
    video_required = serializers.BooleanField(required=False, default=False)
    is_considered_failure = serializers.BooleanField(required=False, default=False)


class ConditionRuleSerializer(serializers.Serializer):
    """
    A single condition rule that controls when a question is shown.

    Conditions reference either:
    - Another question's answer (type="instrument", source=measure_id)
    - A custom condition type (type="simulation", source=registry_slug, etc.)
    """

    # Default supported types - can be extended via registry
    DEFAULT_CONDITION_TYPES = ["instrument", "simulation", "bound"]

    type = serializers.CharField(
        help_text="Condition type: 'instrument' for question references, or custom type"
    )
    source = serializers.CharField(
        help_text="measure_id for instrument conditions, or type-specific identifier"
    )
    match_type = serializers.ChoiceField(
        choices=[
            "match",
            "mismatch",
            "one",
            "zero",
            "any",
            "none",
            "greater_than",
            "less_than",
            "contains",
        ],
        default="match",
        help_text="How to match values: match (exact), one (any of list), zero (not any of list), etc.",
    )
    values = serializers.ListField(
        child=serializers.JSONField(),
        required=False,
        help_text="Values to match against. For boolean, use [true] or [false].",
    )

    def validate(self, data):
        """Validate condition source using registry"""
        condition_type = data.get("type")
        source = data.get("source")
        values = data.get("values", [])

        # Validate via registry (instrument validated later in parent)
        if condition_type != "instrument":
            is_valid, error = ConditionValidatorRegistry.validate(condition_type, source, values)
            if not is_valid:
                raise serializers.ValidationError({"source": error})

        return data


class ConditionGroupSerializer(serializers.Serializer):
    """
    A group of condition rules with AND/OR logic.

    Examples:
        Show if Q1=Yes AND Q2=No:
        {
            "logic": "all",
            "rules": [
                {"type": "instrument", "source": "q1", "match_type": "match", "values": ["Yes"]},
                {"type": "instrument", "source": "q2", "match_type": "match", "values": ["No"]}
            ]
        }

        Show if Q1=Yes OR Q2=Yes:
        {
            "logic": "any",
            "rules": [
                {"type": "instrument", "source": "q1", "match_type": "match", "values": ["Yes"]},
                {"type": "instrument", "source": "q2", "match_type": "match", "values": ["Yes"]}
            ]
        }
    """

    LOGIC_TYPES = ["all", "any", "none"]

    logic = serializers.ChoiceField(
        choices=LOGIC_TYPES,
        default="all",
        help_text="all=AND (all rules must pass), any=OR (one rule must pass), none=NAND (all must fail)",
    )
    rules = ConditionRuleSerializer(many=True, help_text="List of condition rules")

    def validate_rules(self, rules):
        """Ensure at least one rule in the group"""
        if not rules:
            raise serializers.ValidationError("Condition group must have at least one rule")
        return rules


class QuestionConditionSerializer(serializers.Serializer):
    """
    Condition that controls when a question is shown.

    Supports two formats for backward compatibility:

    Simple format (single rule, implicit AND):
        {"type": "instrument", "source": "q1", "match_type": "match", "values": ["Yes"]}

    Group format (multiple rules with logic):
        {"logic": "any", "rules": [...]}

    The serializer normalizes both formats to the group format internally.
    """

    # Fields for simple format (single rule)
    type = serializers.CharField(required=False)
    source = serializers.CharField(required=False)
    match_type = serializers.ChoiceField(
        choices=[
            "match",
            "mismatch",
            "one",
            "zero",
            "any",
            "none",
            "greater_than",
            "less_than",
            "contains",
        ],
        default="match",
        required=False,
    )
    values = serializers.ListField(
        child=serializers.JSONField(),
        required=False,
    )

    # Fields for group format
    logic = serializers.ChoiceField(
        choices=ConditionGroupSerializer.LOGIC_TYPES,
        required=False,
    )
    rules = ConditionRuleSerializer(many=True, required=False)

    def validate(self, data):
        """Validate and normalize condition format"""
        has_simple_fields = data.get("type") is not None
        has_group_fields = data.get("rules") is not None

        if has_simple_fields and has_group_fields:
            raise serializers.ValidationError(
                "Cannot mix simple format (type/source) with group format (logic/rules)"
            )

        if not has_simple_fields and not has_group_fields:
            raise serializers.ValidationError(
                "Must provide either simple format (type, source) or group format (logic, rules)"
            )

        if has_simple_fields:
            # Validate simple format
            if not data.get("source"):
                raise serializers.ValidationError(
                    {"source": "Required for simple condition format"}
                )

            # Validate via registry (instrument validated later in parent)
            condition_type = data["type"]
            if condition_type != "instrument":
                source = data["source"]
                values = data.get("values", [])
                is_valid, error = ConditionValidatorRegistry.validate(
                    condition_type, source, values
                )
                if not is_valid:
                    raise serializers.ValidationError({"source": error})

        if has_group_fields:
            # Validate group format has at least one rule
            if not data.get("rules"):
                raise serializers.ValidationError({"rules": "Required for group condition format"})

        return data

    def to_internal_value(self, data):
        """Convert input data, normalizing to internal format"""
        result = super().to_internal_value(data)

        # Normalize simple format to include a marker for processing
        if result.get("type") is not None:
            result["_format"] = "simple"
        else:
            result["_format"] = "group"
            # Default logic to "all" if not specified
            if "logic" not in result:
                result["logic"] = "all"

        return result


class QuestionSerializer(serializers.Serializer):
    """
    A single question/instrument in the checklist.
    """

    QUESTION_TYPES = [
        "open",
        "multiple-choice",
        "integer",
        "float",
        "date",
        "datetime",
        "cascading-select",
        "evidence",
    ]

    measure_id = serializers.SlugField(
        help_text="Unique identifier for this question within the checklist"
    )
    text = serializers.CharField(help_text="The question text displayed to users")
    description = serializers.CharField(
        required=False,
        allow_blank=True,
        default="",
        help_text="Additional description shown below the question",
    )
    help_text = serializers.CharField(
        required=False,
        allow_blank=True,
        default="",
        help_text="Help text shown on hover or in help modal",
    )
    context = serializers.DictField(
        required=False,
        default=dict,
        help_text="Free-form metadata for outside systems (e.g. {'provides_for': [...]})",
    )
    type = serializers.ChoiceField(
        choices=QUESTION_TYPES,
        default="open",
        help_text="Question type determines input widget",
    )
    responses = serializers.ListField(
        child=serializers.CharField(),
        required=False,
        help_text="For multiple-choice: list of response options",
    )
    response_set = serializers.CharField(
        required=False,
        help_text="Reference to a named response set defined in response_sets",
    )
    required = serializers.BooleanField(
        default=True,
        help_text="Whether this question must be answered",
    )
    test_requirement_type = serializers.ChoiceField(
        choices=["all-pass", "one-pass", "all-fail"],
        default="all-pass",
        required=False,
        help_text="How multiple conditions are evaluated",
    )
    constraints = TypeConstraintsSerializer(
        required=False,
        help_text="Type-specific validation constraints (min/max for numbers, max_length for text, etc.)",
    )
    response_flags = serializers.DictField(
        child=ResponseFlagsSerializer(),
        required=False,
        help_text="Per-response flags like comment_required. Keys are response values.",
    )
    conditions = QuestionConditionSerializer(
        many=True,
        required=False,
        help_text="Conditions that must be met for this question to be shown",
    )
    order = serializers.IntegerField(
        required=False,
        help_text="Explicit ordering (auto-assigned if not provided)",
    )

    def validate(self, data):
        """Validate question configuration"""
        question_type = data.get("type", "open")
        responses = data.get("responses", [])
        response_set = data.get("response_set")
        constraints = data.get("constraints", {})

        # Multiple-choice requires responses or response_set
        if question_type == "multiple-choice" and not responses and not response_set:
            raise serializers.ValidationError(
                {"responses": "Multiple-choice questions require responses or response_set"}
            )

        if question_type == EVIDENCE_TYPE and (
            responses or response_set or data.get("response_flags")
        ):
            raise serializers.ValidationError(
                {"responses": "Evidence questions are answered by files, not responses"}
            )

        # Validate response_flags keys match responses (if inline responses provided)
        response_flags = data.get("response_flags", {})
        if response_flags and responses:
            invalid_keys = set(response_flags.keys()) - set(responses)
            if invalid_keys:
                raise serializers.ValidationError(
                    {
                        "response_flags": (
                            f"Response flags reference unknown responses: {invalid_keys}. "
                            f"Valid responses: {responses}"
                        )
                    }
                )

        # Validate constraints match question type
        if constraints:
            self._validate_constraints_for_type(question_type, constraints)

        return data

    def _validate_constraints_for_type(self, question_type: str, constraints: dict):
        """Validate that constraints are appropriate for the question type"""
        numeric_constraints = {"min", "max"}
        text_constraints = {"max_length"}
        date_constraints = {"min_date", "max_date"}

        provided = set(k for k, v in constraints.items() if v is not None)

        if question_type in ("integer", "float"):
            invalid = provided - numeric_constraints
            if invalid:
                raise serializers.ValidationError(
                    {
                        "constraints": f"Invalid constraints for {question_type} type: {invalid}. Use min/max."
                    }
                )
        elif question_type == "open":
            invalid = provided - text_constraints
            if invalid:
                raise serializers.ValidationError(
                    {
                        "constraints": f"Invalid constraints for open type: {invalid}. Use max_length."
                    }
                )
        elif question_type in ("date", "datetime"):
            invalid = provided - date_constraints
            if invalid:
                raise serializers.ValidationError(
                    {
                        "constraints": f"Invalid constraints for {question_type} type: {invalid}. Use min_date/max_date."
                    }
                )
        elif question_type == EVIDENCE_TYPE:
            invalid = provided - {"accept"}
            if invalid:
                raise serializers.ValidationError(
                    {
                        "constraints": f"Invalid constraints for evidence type: {invalid}. Use accept."
                    }
                )
        elif question_type in ("multiple-choice", "cascading-select"):
            if provided:
                raise serializers.ValidationError(
                    {"constraints": f"{question_type} type does not support constraints"}
                )


REPEAT_SOURCE_KINDS = ("instrument", "simulation-set")


def _sections_error(message):
    return serializers.ValidationError({"sections": message})


class SectionItemField(serializers.Field):
    """One entry of a section's (or a repeat's) ``questions``: a question, or ``{"repeat": {...}}``."""

    default_error_messages = {"invalid": "Expected a question or a repeat object"}

    def to_internal_value(self, data):
        if not isinstance(data, dict):
            self.fail("invalid")
        if "repeat" in data:
            if set(data) != {"repeat"}:
                raise serializers.ValidationError("A repeat item holds only 'repeat'")
            serializer = RepeatSerializer(data=data["repeat"])
            if not serializer.is_valid():
                raise serializers.ValidationError({"repeat": serializer.errors})
            return {"repeat": serializer.validated_data}
        serializer = QuestionSerializer(data=data)
        if not serializer.is_valid():
            raise serializers.ValidationError(serializer.errors)
        return serializer.validated_data

    def to_representation(self, value):
        return value


class RepeatCountSerializer(serializers.Serializer):
    source = serializers.CharField(
        help_text="instrument:<integer measure> or simulation-set:<registered set name>"
    )

    def validate_source(self, value):
        kind, _, name = value.partition(":")
        if kind not in REPEAT_SOURCE_KINDS or not name:
            raise serializers.ValidationError(
                "count source must be instrument:<measure> or simulation-set:<name>"
            )
        return value


class RepeatSerializer(serializers.Serializer):
    """A repeat group: ``questions`` asked once per copy; N copies from ``count.source``."""

    id = serializers.SlugField(help_text="Unique within the checklist (RepeatGroup.slug)")
    name = serializers.CharField(
        required=False,
        allow_blank=True,
        default="",
        help_text="Group name for the default copy label; defaults to the section name",
    )
    count = RepeatCountSerializer()
    max_count = serializers.IntegerField(
        min_value=1,
        max_value=32767,
        error_messages={"required": "max_count required"},
        help_text="Copies past it are not shown",
    )
    label = serializers.CharField(
        required=False,
        allow_blank=True,
        default="",
        help_text="Copy heading template: {n} ordinal, {label} bound object's label",
    )
    conditions = QuestionConditionSerializer(
        many=True, required=False, help_text="Gate the whole group (sources outside it only)"
    )
    questions = serializers.ListField(child=SectionItemField(), allow_empty=False)

    def validate_questions(self, items):
        if any("repeat" in item for item in items):
            raise serializers.ValidationError("nested repeat: a repeat cannot hold a repeat")
        return items


class SectionSerializer(serializers.Serializer):
    """
    A section/group of questions in the checklist.
    """

    name = serializers.CharField(help_text="Section name displayed as header")
    slug = serializers.SlugField(
        required=False,
        help_text="URL-safe identifier (auto-generated from name if not provided)",
    )
    questions = serializers.ListField(
        child=SectionItemField(), help_text="Questions and repeat items in this section"
    )
    order = serializers.IntegerField(
        required=False,
        help_text="Section ordering (auto-assigned if not provided)",
    )

    def validate_questions(self, questions):
        """Ensure at least one question per section"""
        if not questions:
            raise serializers.ValidationError("Each section must have at least one question")
        return questions


class CollectionSchemaSerializer(serializers.Serializer):
    """
    Top-level collection schema serializer.

    Validates the complete JSON schema for a collection request definition.
    Used to validate checklist_schema JSONField on templates before saving.
    """

    version = serializers.CharField(
        default="1.0",
        help_text="Schema version for future compatibility",
    )
    name = serializers.CharField(help_text="Human-readable checklist name")
    slug = serializers.SlugField(
        required=False,
        help_text="URL-safe identifier (auto-generated from name if not provided)",
    )
    description = serializers.CharField(
        required=False,
        allow_blank=True,
        default="",
        help_text="Checklist description",
    )

    # Reusable response sets
    response_sets = serializers.DictField(
        child=serializers.ListField(child=serializers.CharField()),
        required=False,
        help_text="Named response sets that can be referenced by questions",
    )

    sections = SectionSerializer(many=True, help_text="Sections containing questions")

    def validate_sections(self, sections):
        """Ensure at least one section"""
        if not sections:
            raise serializers.ValidationError("Checklist must have at least one section")
        return sections

    def validate(self, data):
        """Cross-field validation"""
        sections = data.get("sections", [])
        response_sets = data.get("response_sets", {})
        self._validate_repeats(sections)

        # Collect all measure_ids and their responses for validation
        all_measure_ids = set()
        duplicate_ids = set()
        question_responses = {}  # measure_id -> list of valid response values

        for question, _repeat in iter_questions(sections):
            measure_id = question.get("measure_id")
            if measure_id in all_measure_ids:
                duplicate_ids.add(measure_id)
            all_measure_ids.add(measure_id)

            # Collect valid responses for this question
            responses = question.get("responses", [])
            response_set_name = question.get("response_set")
            if response_set_name and response_set_name in response_sets:
                responses = response_sets[response_set_name]
            question_responses[measure_id] = responses

        if duplicate_ids:
            raise serializers.ValidationError(
                {"sections": f"Duplicate measure_ids found: {duplicate_ids}"}
            )

        # Match types that require values to match source question's responses
        value_match_types = {"match", "mismatch", "one"}

        # Validate instrument condition sources reference valid measure_ids
        # Validate response_set references
        for question, _repeat in iter_questions(sections):
            # Validate response_set reference
            response_set_name = question.get("response_set")
            if response_set_name and response_set_name not in response_sets:
                raise serializers.ValidationError(
                    {
                        "sections": (
                            f"Question '{question.get('measure_id')}' references "
                            f"unknown response_set: '{response_set_name}'"
                        )
                    }
                )

            # Validate instrument conditions
            for condition in question.get("conditions", []):
                self._validate_condition(
                    condition,
                    question.get("measure_id"),
                    all_measure_ids,
                    question_responses,
                    value_match_types,
                )

        return data

    def _validate_repeats(self, sections):
        """Repeat rules (spec §3): one group per measure, counts, and where conditions may read."""
        group_of, types, repeats = {}, {}, []
        for section in sections:
            for item in section.get("questions", []):
                repeat = item.get("repeat")
                if repeat is None:
                    self._place(group_of, item["measure_id"], None)
                    types[item["measure_id"]] = item.get("type", "open")
                    continue
                if any(seen["id"] == repeat["id"] for seen in repeats):
                    raise _sections_error(f"duplicate repeat id: '{repeat['id']}'")
                repeats.append(repeat)
                for question in repeat.get("questions", []):
                    self._place(group_of, question["measure_id"], repeat["id"])
                    types[question["measure_id"]] = question.get("type", "open")
        for section in sections:
            for item in section.get("questions", []):
                if "repeat" not in item:
                    self._validate_outside_rules(item, group_of)
        for repeat in repeats:
            self._validate_repeat(repeat, group_of, types)

    @staticmethod
    def _place(group_of, measure_id, repeat_id):
        if measure_id in group_of and (group_of[measure_id] is not None or repeat_id is not None):
            raise _sections_error(
                f"measure in two groups: '{measure_id}' is in more than one place and a repeat"
            )
        group_of[measure_id] = repeat_id

    @staticmethod
    def _validate_outside_rules(question, group_of):
        measure_id = question["measure_id"]
        for rule in iter_rules(question.get("conditions", [])):
            source = rule.get("source")
            if rule.get("type") == "bound":
                raise _sections_error(
                    f"bound condition requires simulation-set: '{measure_id}' is not in a "
                    f"simulation-set: repeat"
                )
            if rule.get("type") == "instrument" and group_of.get(source) is not None:
                raise _sections_error(
                    f"outside condition on repeated measure: '{measure_id}' reads '{source}' "
                    f"inside repeat '{group_of[source]}'"
                )

    @staticmethod
    def _validate_repeat(repeat, group_of, types):
        repeat_id = repeat["id"]
        kind, _, name = repeat["count"]["source"].partition(":")
        if kind == "instrument":
            if group_of.get(name) is not None:
                raise _sections_error(
                    f"count instrument inside group: repeat '{repeat_id}' counts '{name}', "
                    f"which is inside repeat '{group_of[name]}'"
                )
            if types.get(name) != "integer":
                raise _sections_error(
                    f"count instrument not integer: repeat '{repeat_id}' counts '{name}', "
                    f"which is not an integer question of this checklist"
                )
        for rule in iter_rules(repeat.get("conditions", [])):
            source = rule.get("source")
            in_a_group = rule.get("type") == "instrument" and group_of.get(source) is not None
            if rule.get("type") == "bound" or in_a_group:
                raise _sections_error(
                    f"group condition uses in-group or bound source: repeat '{repeat_id}' "
                    f"reads {rule.get('type')}:{source}"
                )
            if rule.get("type") == "instrument" and source not in group_of:
                raise _sections_error(
                    f"Repeat '{repeat_id}' has condition referencing unknown measure_id: '{source}'"
                )
        for question in repeat.get("questions", []):
            for rule in iter_rules(question.get("conditions", [])):
                source = rule.get("source")
                if rule.get("type") == "bound" and kind != "simulation-set":
                    raise _sections_error(
                        f"bound condition requires simulation-set: '{question['measure_id']}' "
                        f"is in repeat '{repeat_id}', counted by {repeat['count']['source']}"
                    )
                if rule.get("type") == "instrument" and group_of.get(source) not in (
                    None,
                    repeat_id,
                ):
                    raise _sections_error(
                        f"outside condition on repeated measure: '{question['measure_id']}' "
                        f"reads '{source}' inside repeat '{group_of[source]}'"
                    )

    def _validate_condition(
        self, condition, question_id, all_measure_ids, question_responses, value_match_types
    ):
        """Validate a single condition or condition group."""
        # Handle group format conditions
        if condition.get("rules"):
            for rule in condition.get("rules", []):
                self._validate_condition_rule(
                    rule, question_id, all_measure_ids, question_responses, value_match_types
                )
        else:
            # Simple format
            self._validate_condition_rule(
                condition, question_id, all_measure_ids, question_responses, value_match_types
            )

    def _validate_condition_rule(
        self, rule, question_id, all_measure_ids, question_responses, value_match_types
    ):
        """Validate a single condition rule."""
        if rule.get("type") != "instrument":
            return

        source = rule.get("source")
        if source not in all_measure_ids:
            raise serializers.ValidationError(
                {
                    "sections": (
                        f"Question '{question_id}' has condition "
                        f"referencing unknown measure_id: '{source}'"
                    )
                }
            )

        # Validate values match the source question's responses (case-insensitive)
        match_type = rule.get("match_type", "match")
        values = rule.get("values", [])
        source_responses = question_responses.get(source, [])

        # Only validate values for match types that reference response values
        if match_type in value_match_types and values and source_responses:
            # Normalize responses for case-insensitive comparison
            normalized_responses = {r.lower().strip(): r for r in source_responses}

            invalid_values = []
            for value in values:
                # Convert to string for comparison (responses are strings)
                str_value = str(value) if not isinstance(value, str) else value
                normalized_value = str_value.lower().strip()
                if normalized_value not in normalized_responses:
                    invalid_values.append(str_value)

            if invalid_values:
                raise serializers.ValidationError(
                    {
                        "sections": (
                            f"Question '{question_id}' has condition with invalid values "
                            f"for source '{source}': {invalid_values}. "
                            f"Valid responses are: {source_responses}"
                        )
                    }
                )


# Alias for backward compatibility
ChecklistSchemaSerializer = CollectionSchemaSerializer
