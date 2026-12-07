from rest_framework import serializers

from course.models import Course  # change to your Course model
from .models import QuestionBank


class QuestionSerializer(serializers.ModelSerializer):
    # The Angular form sends "courseId"; it maps to the course foreign key.
    courseId = serializers.PrimaryKeyRelatedField(source="course", queryset=Course.objects.all())
    course_name = serializers.CharField(source="course.course_name", read_only=True)
    options = serializers.ListField(
        child=serializers.CharField(allow_blank=True),
        required=False,
        allow_empty=True,
    )

    class Meta:
        model = QuestionBank
        fields = [
            "id", "courseId", "course_name", "text", "answer", "options",
            "topic", "type", "difficulty", "marks",
        ]

    def validate_text(self, value):
        if len(value.strip()) < 3:
            raise serializers.ValidationError("Enter the question (at least 3 characters).")
        return value.strip()

    def validate_marks(self, value):
        if value < 1:
            raise serializers.ValidationError("Marks must be at least 1.")
        return value

    def validate(self, data):
        # Answer rules depend on the question type, so check them here (not in validate_answer).
        qtype = data.get("type")
        answer = (data.get("answer") or "").strip()
        options = [o.strip() for o in (data.get("options") or [])]

        if qtype == "True/False":
            if answer not in ("True", "False"):
                raise serializers.ValidationError({"answer": "Answer must be True or False."})
            options = []
        elif qtype == "MCQ":
            if len(options) != 4 or len(set(options)) != 4 or any(not o for o in options):
                raise serializers.ValidationError({"options": "Provide 4 different, non-empty options."})
            if answer not in options:
                raise serializers.ValidationError({"answer": "Answer must match one of the 4 options."})
        else:  # Short answer: any non-empty text
            if not answer:
                raise serializers.ValidationError({"answer": "Answer is required."})
            options = []

        data["answer"] = answer
        data["options"] = options
        return data