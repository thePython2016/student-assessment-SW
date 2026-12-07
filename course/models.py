from django.db import models


class Course(models.Model):
    course_name = models.CharField(max_length=200)
    course_code = models.CharField(max_length=20, unique=True)
    department = models.ForeignKey(
        "department.Department",
        on_delete=models.PROTECT,
        related_name="courses",
    )
    credits = models.PositiveSmallIntegerField()
    instructor = models.ForeignKey(
        "instructor.Instructor",
        on_delete=models.PROTECT,
        related_name="courses",
    )
    description = models.TextField(blank=True)
    class Meta:
        db_table="Course"

    def __str__(self):
        return f"{self.course_code} - {self.course_name}"