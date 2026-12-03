from django.contrib import admin

from .models import OutboxEvento


@admin.register(OutboxEvento)
class OutboxEventoAdmin(admin.ModelAdmin):
    list_display = ("creado_en", "tipo", "actor", "agregado_tipo", "agregado_id", "publicado_en")
    list_filter = ("tipo", "agregado_tipo")
    search_fields = ("agregado_id", "actor", "correlacion")

    # Solo lectura, también para TI (RNF03).
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
