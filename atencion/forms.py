from django import forms

from .models import Operacion, Rechazo, ResultadoAduanas, ResultadoPDI


class ConsultaForm(forms.Form):
    cliente_id = forms.UUIDField(widget=forms.HiddenInput)
    booking = forms.CharField(label="Booking", max_length=40,
                              help_text="Si el booking no está registrado, se asocia a este cliente.")
    operacion = forms.ChoiceField(label="Operación", choices=Operacion.choices)
    solicitud_id = forms.UUIDField(widget=forms.HiddenInput, required=False)


class PreparacionForm(forms.Form):
    representante_nombre = forms.CharField(label="Nombre del representante", max_length=200, required=False)
    representante_rut = forms.CharField(label="RUT del representante", max_length=12, required=False)
    identificacion = forms.FileField(label="Cédula de identidad (PDF, JPG o PNG)", required=False)
    poder = forms.FileField(label="Poder notarial (PDF, JPG o PNG)", required=False)
    pdi = forms.ChoiceField(label="Consulta PDI", choices=ResultadoPDI.choices)
    aduanas = forms.ChoiceField(label="Verificación de aduanas", choices=ResultadoAduanas.choices)


class ConfirmarEntregaForm(forms.Form):
    clave = forms.UUIDField(widget=forms.HiddenInput)
    folio_bl = forms.CharField(label="Folio del BL emitido", max_length=40,
                               help_text="Se captura después de emitir el BL en el sistema externo.")


class RechazoForm(forms.Form):
    clave = forms.UUIDField(widget=forms.HiddenInput)
    motivo = forms.ChoiceField(choices=[("", "Seleccione el motivo…")] + Rechazo.Motivo.choices)
    comentario = forms.CharField(widget=forms.Textarea(attrs={"rows": 2}), required=False, max_length=1000)
