import json
from decimal import Decimal
from pathlib import Path

from django import forms
from django.db.models import Max
from django.forms import modelformset_factory
from django.utils.text import slugify

from .models import (
    AddOn,
    ExperienceCredential,
    ExperienceSlide,
    InstagramMedia,
    PortfolioCategory,
    PortfolioSettings,
    Service,
)


class PortfolioCategoryForm(forms.ModelForm):
    class Meta:
        model = PortfolioCategory
        fields = ["name", "sort_order", "active"]
        labels = {"name": "Nombre", "sort_order": "Orden", "active": "Activa"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not self.instance.pk:
            self.initial["active"] = False

    def clean(self):
        cleaned_data = super().clean()
        name = cleaned_data.get("name", "").strip()
        if name:
            if not self.instance.pk:
                last_order = PortfolioCategory.objects.aggregate(last_order=Max("sort_order"))["last_order"]
                cleaned_data["sort_order"] = last_order + 1 if last_order is not None else 0
                self.instance.sort_order = cleaned_data["sort_order"]
            slug = slugify(name)[:40]
            if not slug:
                self.add_error("name", "Usa un nombre con letras o números.")
            elif PortfolioCategory.objects.filter(slug=slug).exclude(pk=self.instance.pk).exists():
                self.add_error("name", "Ya existe una categoría con ese nombre o slug.")
            else:
                self.instance.slug = slug
        return cleaned_data


class PortfolioMediaForm(forms.ModelForm):
    class Meta:
        model = InstagramMedia
        fields = ["category", "is_visible"]
        labels = {"category": "Categoría", "is_visible": "Visible en el sitio"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        category_field = self.fields["category"]
        if isinstance(category_field, forms.ModelChoiceField):
            category_field.queryset = PortfolioCategory.objects.all()
            category_field.required = False


class PortfolioSettingsForm(forms.ModelForm):
    class Meta:
        model = PortfolioSettings
        fields = [
            "season_mode", "cop_per_usd", "cop_per_ves", "booking_buffer_minutes", "booking_wizard_layout",
            "hero_media", "hero_media_index", "hero_video_sequence", "hero_image", "hero_video", "hero_alt",
        ]
        labels = {
            "season_mode": "Modo estacional",
            "cop_per_usd": "Pesos colombianos por dólar estadounidense",
            "cop_per_ves": "Tasa manual fronteriza: pesos colombianos por 1 VES",
            "booking_buffer_minutes": "Margen entre sesiones",
            "booking_wizard_layout": "Diseño del flujo de reservas",
            "hero_media": "Medio de Instagram",
            "hero_media_index": "Foto o video del carrusel",
            "hero_video_sequence": "Reproducir videos de Instagram en secuencia",
            "hero_image": "Foto desde el equipo",
            "hero_video": "Video desde el equipo",
            "hero_alt": "Texto alternativo",
        }
        widgets = {
            "cop_per_usd": forms.NumberInput(attrs={"min": 1, "max": 10000000, "step": 1, "inputmode": "numeric"}),
            "cop_per_ves": forms.NumberInput(attrs={"min": 0.0001, "max": 10000000, "step": 0.0001, "inputmode": "decimal"}),
            "hero_image": forms.FileInput(attrs={"accept": "image/*"}),
            "hero_video": forms.FileInput(attrs={"accept": "video/mp4,video/webm"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["season_mode"].required = False
        self.fields["cop_per_usd"].required = False
        self.initial.setdefault("cop_per_usd", self.instance.cop_per_usd or 3500)
        self.initial.setdefault("cop_per_ves", self.instance.cop_per_ves or Decimal("3.0000"))
        self.initial.setdefault("season_mode", self.instance.season_mode or PortfolioSettings.SeasonMode.AUTOMATIC)
        hero_media_field = self.fields["hero_media"]
        if isinstance(hero_media_field, forms.ModelChoiceField):
            hero_media_field.queryset = InstagramMedia.objects.order_by("-published_at")
            hero_media_field.required = False
            hero_media_field.empty_label = "Usar archivo del equipo o portada predeterminada"
            hero_media_field.label_from_instance = lambda obj: (
                f"{obj.caption[:65] or 'Publicación de Instagram'} · {obj.published_at:%d/%m/%Y}"
            )
            hero_media_field.widget = InstagramHeroMediaSelect(attrs={"data-hero-media-select": "true"})
        selected_media_id = self.data.get(self.add_prefix("hero_media"), self.instance.hero_media_id)
        selected_media = InstagramMedia.objects.filter(pk=selected_media_id).first() if selected_media_id else None
        media_types = _instagram_media_types(selected_media)
        if isinstance(hero_media_field, forms.ModelChoiceField):
            hero_media_field.widget.choices = [("", hero_media_field.empty_label)]
            hero_media_field.widget.attrs["data-media-types"] = json.dumps(media_types)
            if selected_media:
                hero_media_field.widget.choices.append((selected_media.pk, hero_media_field.label_from_instance(selected_media)))
        index_choices = [
            (str(index), f"Medio {index + 1} · {'Video' if media_type == 'VIDEO' else 'Foto'}")
            for index, media_type in enumerate(media_types)
        ] or [("0", "Medio 1 · Foto")]
        initial_index = self.instance.hero_media_index
        if initial_index >= len(media_types):
            initial_index = 0
        self.fields["hero_media_index"] = forms.TypedChoiceField(
            choices=index_choices,
            coerce=int,
            empty_value=None,
            required=False,
            initial=initial_index,
            label="Foto o video del carrusel",
            widget=forms.Select(attrs={"data-hero-media-index": "true"}),
        )

    def clean_cop_per_usd(self):
        return self.cleaned_data.get("cop_per_usd") or self.instance.cop_per_usd or 3500

    def clean_cop_per_ves(self):
        return self.cleaned_data.get("cop_per_ves") or self.instance.cop_per_ves or Decimal("3.0000")

    def clean(self):
        cleaned_data = super().clean()
        if not cleaned_data.get("season_mode"):
            cleaned_data["season_mode"] = self.instance.season_mode or PortfolioSettings.SeasonMode.AUTOMATIC
        uploaded_image = self.files.get(self.add_prefix("hero_image"))
        uploaded_video = self.files.get(self.add_prefix("hero_video"))
        if uploaded_image and uploaded_video:
            self.add_error("hero_image", "Elige una foto o un video, no ambos.")
            self.add_error("hero_video", "Elige una foto o un video, no ambos.")
        if uploaded_image:
            if uploaded_image.size > 10 * 1024 * 1024:
                self.add_error("hero_image", "La imagen no puede superar los 10 MB.")
            cleaned_data["hero_media"] = None
            cleaned_data["hero_media_index"] = 0
            cleaned_data["hero_video"] = ""
            cleaned_data["hero_video_sequence"] = False
        if uploaded_video:
            if uploaded_video.size > 100 * 1024 * 1024:
                self.add_error("hero_video", "El video no puede superar los 100 MB.")
            if Path(uploaded_video.name).suffix.lower() not in {".mp4", ".webm"}:
                self.add_error("hero_video", "Usa un video MP4 o WEBM.")
            cleaned_data["hero_media"] = None
            cleaned_data["hero_media_index"] = 0
            cleaned_data["hero_image"] = ""
            cleaned_data["hero_video_sequence"] = False
        if cleaned_data.get("hero_media"):
            cleaned_data["hero_image"] = ""
            cleaned_data["hero_video"] = ""
            cleaned_data["hero_video_sequence"] = False
        if cleaned_data.get("hero_video_sequence"):
            if uploaded_image or uploaded_video:
                self.add_error("hero_video_sequence", "Quita el archivo local para usar la secuencia de Instagram.")
            cleaned_data["hero_media"] = None
            cleaned_data["hero_media_index"] = 0
            cleaned_data["hero_image"] = ""
            cleaned_data["hero_video"] = ""
        if not cleaned_data.get("hero_media"):
            cleaned_data["hero_media_index"] = 0
        return cleaned_data


class ExperienceSlideForm(forms.ModelForm):
    class Meta:
        model = ExperienceSlide
        fields = ["eyebrow", "chapter_label", "title", "body", "quote", "citation", "photo", "photo_alt"]
        labels = {
            "eyebrow": "Línea superior",
            "chapter_label": "Nombre de la escena",
            "title": "Título",
            "body": "Texto principal",
            "quote": "Cita destacada",
            "citation": "Referencia APA 7",
            "photo": "Fotografía para esta escena",
            "photo_alt": "Descripción de la fotografía",
        }
        widgets = {
            "body": forms.Textarea(attrs={"rows": 5}),
            "quote": forms.Textarea(attrs={"rows": 2}),
            "citation": forms.Textarea(attrs={"rows": 2}),
            "photo": forms.ClearableFileInput(attrs={"accept": "image/jpeg,image/png,image/webp"}),
        }

    def clean_photo(self):
        photo = self.cleaned_data.get("photo")
        if photo and getattr(photo, "size", 0) > 10 * 1024 * 1024:
            raise forms.ValidationError("La fotografía no puede superar los 10 MB.")
        return photo


class ExperienceCredentialForm(forms.ModelForm):
    class Meta:
        model = ExperienceCredential
        fields = ["title", "institution", "year", "description", "photo", "photo_alt"]
        labels = {
            "title": "Nombre del certificado o estudio",
            "institution": "Institución emisora",
            "year": "Año",
            "description": "Descripción",
            "photo": "Imagen del certificado",
            "photo_alt": "Descripción de la imagen",
        }
        widgets = {
            "description": forms.Textarea(attrs={"rows": 3}),
            "photo": forms.ClearableFileInput(attrs={"accept": "image/jpeg,image/png,image/webp"}),
        }

    def clean_photo(self):
        photo = self.cleaned_data.get("photo")
        if photo and getattr(photo, "size", 0) > 10 * 1024 * 1024:
            raise forms.ValidationError("La imagen no puede superar los 10 MB.")
        return photo


def _instagram_media_types(media):
    items = media.media_items if media and isinstance(media.media_items, list) else []
    types = [str(item.get("type", "IMAGE")).upper() for item in items if isinstance(item, dict)]
    return types or (["VIDEO"] if media and media.media_type.upper() in {"VIDEO", "REELS"} else ["IMAGE"])


class InstagramHeroMediaSelect(forms.Select):
    def create_option(self, name, value, label, selected, index, subindex=None, attrs=None):
        option = super().create_option(name, value, label, selected, index, subindex=subindex, attrs=attrs)
        media = getattr(value, "instance", None)
        if media:
            option["attrs"]["data-media-types"] = json.dumps(_instagram_media_types(media))
        return option


class ServicePricingForm(forms.ModelForm):
    class Meta:
        model = Service
        fields = ["title", "base_price", "base_hours", "hourly_rate", "active"]
        labels = {
            "title": "Servicio",
            "base_price": "Precio base · USD",
            "base_hours": "Horas incluidas",
            "hourly_rate": "Cada hora extra · USD",
            "active": "Activo",
        }


class AddOnPricingForm(forms.ModelForm):
    class Meta:
        model = AddOn
        fields = ["name", "price", "active"]
        labels = {"name": "Adicional", "price": "Precio · USD", "active": "Activo"}


PortfolioCategoryFormSet = modelformset_factory(
    PortfolioCategory, form=PortfolioCategoryForm, extra=1, can_delete=False
)
PortfolioMediaFormSet = modelformset_factory(
    InstagramMedia, form=PortfolioMediaForm, extra=0, can_delete=False
)
ServicePricingFormSet = modelformset_factory(
    Service, form=ServicePricingForm, extra=0, can_delete=False
)
AddOnPricingFormSet = modelformset_factory(
    AddOn, form=AddOnPricingForm, extra=0, can_delete=False
)
ExperienceSlideFormSet = modelformset_factory(
    ExperienceSlide, form=ExperienceSlideForm, extra=0, can_delete=False
)
ExperienceCredentialFormSet = modelformset_factory(
    ExperienceCredential, form=ExperienceCredentialForm, extra=2, can_delete=True, max_num=16, validate_max=True
)