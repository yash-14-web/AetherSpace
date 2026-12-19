from django.apps import AppConfig


class TasksConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'tasks'

    def ready(self):
        from tasks.activity_categories import setup_activity_category_patch
        setup_activity_category_patch()
