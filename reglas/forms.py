from django import forms

from clientes.models import Cliente

from .models import Alcance

FORMATO = "%Y-%m-%dT%H:%M"


class FechaHora(forms.DateTimeInput):
    input_type = "datetime-local"

    def __init__(self, **kwargs):
        super().__init__(format=FORMATO, **kwargs)


class VersionForm(forms.Form):
    """Campos de una versión: vigencia, motivo y respaldo de Finanzas (UI-02)."""

    base_numero = forms.IntegerField(widget=forms.HiddenInput, required=False)
    inicio = forms.DateTimeField(widget=FechaHora(), input_formats=[FORMATO])
    termino = forms.DateTimeField(label="Término", widget=FechaHora(), input_formats=[FORMATO],
                                  help_text="Obligatorio: toda exención vence.")
    motivo = forms.CharField(widget=forms.Textarea(attrs={"rows": 2}), max_length=1000)
    solicitante_finanzas = forms.CharField(label="Solicitante de Finanzas", required=False, max_length=200,
                                           help_text="Persona de Finanzas que pidió la exención.")
    respaldo = forms.FileField(label="Respaldo de Finanzas", required=False,
                               help_text="PDF, JPG o PNG, máximo 10 MB.")
    comentario_cambio = forms.CharField(label="Comentario del cambio", required=False, max_length=300)

    def clean(self):
        datos = super().clean()
        inicio, termino = datos.get("inicio"), datos.get("termino")
        if inicio and termino and inicio >= termino:
            self.add_error("termino", "El término debe ser posterior al inicio.")
        return datos


class ReglaNuevaForm(VersionForm):
    codigo_sap = forms.CharField(label="Cliente que reserva (código SAP)", max_length=30)
    alcance = forms.ChoiceField(choices=Alcance.choices)

    field_order = ["codigo_sap", "alcance", "inicio", "termino", "motivo", "solicitante_finanzas", "respaldo"]

    def clean_codigo_sap(self):
        sap = self.cleaned_data["codigo_sap"].strip()
        try:
            self.cliente = Cliente.objects.get(codigo_sap=sap, activo=True)
        except Cliente.DoesNotExist:
            raise forms.ValidationError("No existe un cliente activo con ese código SAP. Impórtelo primero.")
        return sap


class DesactivarForm(forms.Form):
    base_numero = forms.IntegerField(widget=forms.HiddenInput)
    motivo = forms.CharField(widget=forms.Textarea(attrs={"rows": 2}), max_length=1000)
    solicitante_finanzas = forms.CharField(label="Solicitante de Finanzas (si es una revocación)",
                                           required=False, max_length=200)
