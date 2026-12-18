from django.apps import AppConfig


class FilesConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'files'
    verbose_name = 'Files & Storage'

    def ready(self):
        from django.db.models.signals import post_delete, post_save
        from .models import FileVersion, Folder, PendingStorageDeletion, StoredFile

        def _clear_ws_cache(ws_id):
            if ws_id:
                from .services import invalidate_workspace_storage_display_cache
                invalidate_workspace_storage_display_cache(ws_id)

        def _on_direct_ws_model(sender, instance, **kwargs):
            _clear_ws_cache(getattr(instance, 'workspace_id', None))

        def _on_file_version(sender, instance, **kwargs):
            file_obj = getattr(instance, 'file', None)
            _clear_ws_cache(getattr(file_obj, 'workspace_id', None))

        for model_cls in (StoredFile, Folder, PendingStorageDeletion):
            post_save.connect(_on_direct_ws_model, sender=model_cls, weak=False)
            post_delete.connect(_on_direct_ws_model, sender=model_cls, weak=False)

        post_save.connect(_on_file_version, sender=FileVersion, weak=False)
        post_delete.connect(_on_file_version, sender=FileVersion, weak=False)

        try:
            from chat.models import MessageAttachment

            def _on_chat_att(sender, instance, **kwargs):
                msg = getattr(instance, 'message', None)
                _clear_ws_cache(getattr(msg, 'workspace_id', None))

            post_save.connect(_on_chat_att, sender=MessageAttachment, weak=False)
            post_delete.connect(_on_chat_att, sender=MessageAttachment, weak=False)
        except Exception:
            pass
