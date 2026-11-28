from django.contrib import admin

from .models import Communication, Consent


@admin.register(Communication)
class CommunicationAdmin(admin.ModelAdmin):
    list_display = ("title", "recurrent")
    search_fields = ("title", "title_it", "title_en")
    list_filter = ("recurrent",)
    filter_horizontal = ("events", "extra_items", "plans")


@admin.register(Consent)
class ConsentAdmin(admin.ModelAdmin):
    list_display = ("user", "communication", "contribution", "date", "expiration_date")
    search_fields = (
        "user__first_name", "user__last_name", "user__email",
        "communication__title",
    )
    ordering = ("-date",)
    list_filter = ("communication",)
    autocomplete_fields = ("communication", "user", "contribution")
    readonly_fields = ("date", "desc_it_signed", "desc_en_signed")
