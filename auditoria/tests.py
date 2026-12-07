"""Pruebas de auditoría: solo inserción y misma transacción que el hecho (RF15, RNF03)."""
from django.core.exceptions import ValidationError
from django.db import transaction
from django.test import TestCase, TransactionTestCase

from auditoria.models import OutboxEvento
from auditoria.servicios import registrar_evento


class AuditoriaTests(TestCase):
    def _evento(self):
        with transaction.atomic():
            return registrar_evento(tipo="PRUEBA", actor="t", agregado_tipo="X", agregado_id="1")

    def test_no_se_puede_editar(self):
        ev = self._evento()
        ev.tipo = "ALTERADO"
        with self.assertRaises(ValidationError):
            ev.save()

    def test_no_se_puede_borrar(self):
        ev = self._evento()
        with self.assertRaises(ValidationError):
            ev.delete()

    def test_solo_se_puede_marcar_publicado(self):
        from django.utils import timezone
        ev = self._evento()
        ev.publicado_en = timezone.now()
        ev.save(update_fields=["publicado_en"])

    def test_si_el_hecho_se_revierte_el_evento_tambien(self):
        try:
            with transaction.atomic():
                registrar_evento(tipo="REVERTIDO", actor="t", agregado_tipo="X", agregado_id="1")
                raise RuntimeError("falla del hecho de negocio")
        except RuntimeError:
            pass
        self.assertFalse(OutboxEvento.objects.filter(tipo="REVERTIDO").exists())



class AuditoriaFueraDeTransaccionTests(TransactionTestCase):
    def test_exige_transaccion(self):
        with self.assertRaises(RuntimeError):
            registrar_evento(tipo="SIN_TX", actor="t", agregado_tipo="X", agregado_id="1")


def _valor(doc, ruta):
    for parte in ruta.split("."):
        doc = doc.get(parte) if isinstance(doc, dict) else None
    return doc


class ColeccionFalsa:
    """Sustituto mínimo de una colección de MongoDB: insert_one, find_one y find.

    Puede "caerse" después de N inserciones, para simular MongoDB no disponible.
    """

    def __init__(self, caer_despues_de=None):
        self.documentos = {}
        self.inserciones = 0
        self.caer_despues_de = caer_despues_de

    def _filtrar(self, filtro):
        return [d for d in self.documentos.values() if all(_valor(d, k) == v for k, v in (filtro or {}).items())]

    def _ordenar(self, docs, sort):
        for campo, sentido in reversed(sort or []):
            docs = sorted(docs, key=lambda d: _valor(d, campo), reverse=sentido < 0)
        return docs

    def insert_one(self, documento):
        from auditoria.mongo import ClaveDuplicada
        if self.caer_despues_de is not None and self.inserciones >= self.caer_despues_de:
            raise ConnectionError("MongoDB no disponible")
        if documento["_id"] in self.documentos:
            raise ClaveDuplicada(documento["_id"])
        self.inserciones += 1
        self.documentos[documento["_id"]] = __import__("copy").deepcopy(documento)

    def find_one(self, filtro=None, sort=None):
        docs = self._ordenar(self._filtrar(filtro), sort)
        return docs[0] if docs else None

    def find(self, filtro=None, sort=None, projection=None):
        return iter(self._ordenar(self._filtrar(filtro), sort))


class CP13PublicacionOutboxTests(TestCase):
    """CP-13: con MongoDB caído el evento queda en outbox y se publica una sola vez al volver."""

    def _eventos(self, n, agregado_id=None):
        with transaction.atomic():
            return [registrar_evento(tipo="PRUEBA", actor="t", agregado_tipo="X",
                                     agregado_id=agregado_id or str(i)) for i in range(n)]

    def test_cp13_mongo_caido_y_luego_recuperado(self):
        from auditoria import mongo
        self._eventos(3)
        coleccion = ColeccionFalsa(caer_despues_de=1)
        with self.assertRaises(ConnectionError):
            mongo.publicar(coleccion, lote=10)
        # Solo el primero quedó marcado; los otros siguen pendientes en SQL.
        self.assertEqual(OutboxEvento.objects.filter(publicado_en__isnull=True).count(), 2)
        coleccion.caer_despues_de = None  # MongoDB vuelve
        self.assertEqual(mongo.publicar(coleccion, lote=10), 2)
        self.assertEqual(len(coleccion.documentos), 3)
        self.assertEqual(OutboxEvento.objects.filter(publicado_en__isnull=True).count(), 0)
        self.assertEqual(mongo.publicar(coleccion, lote=10), 0)  # nada nuevo

    def test_corte_entre_insertar_y_marcar_no_duplica(self):
        from auditoria import mongo
        (ev,) = self._eventos(1)
        coleccion = ColeccionFalsa()
        mongo.publicar(coleccion, lote=10)
        OutboxEvento.objects.filter(pk=ev.pk).update(publicado_en=None)  # se perdió la marca
        self.assertEqual(mongo.publicar(coleccion, lote=10), 0)
        self.assertEqual(len(coleccion.documentos), 1)
        self.assertIsNotNone(OutboxEvento.objects.get(pk=ev.pk).publicado_en)

    def test_documento_con_la_estructura_del_9(self):
        from auditoria import mongo
        self._eventos(1)
        coleccion = ColeccionFalsa()
        mongo.publicar(coleccion)
        doc = next(iter(coleccion.documentos.values()))
        for campo in ("_id", "schema_version", "tipo", "ocurrido_en", "actor", "correlacion", "detalle", "integridad"):
            self.assertIn(campo, doc)
        self.assertEqual(doc["actor"], {"subject": "t", "canal": "WEB"})
        self.assertEqual(doc["integridad"]["secuencia"], 1)
        self.assertIsNone(doc["integridad"]["anterior"])

    def test_cadena_de_hashes_detecta_alteracion_y_falta(self):
        from auditoria import mongo
        self._eventos(3, agregado_id="R1")
        coleccion = ColeccionFalsa()
        mongo.publicar(coleccion)
        docs = sorted(coleccion.documentos.values(), key=lambda d: d["integridad"]["secuencia"])
        self.assertEqual(docs[1]["integridad"]["anterior"], docs[0]["integridad"]["hash"])
        self.assertTrue(mongo.verificar(coleccion)["aprobado"])

        docs[1]["detalle"]["agregado_a_mano"] = True  # alguien edita el documento en MongoDB
        informe = mongo.verificar(coleccion)
        self.assertFalse(informe["aprobado"])
        self.assertTrue(any("alterado" in p for p in informe["problemas"]))

        del docs[1]["detalle"]["agregado_a_mano"]
        del coleccion.documentos[docs[1]["_id"]]  # alguien borra un evento
        informe = mongo.verificar(coleccion)
        self.assertTrue(any("Falta un evento" in p for p in informe["problemas"]))
        self.assertTrue(any("no están en MongoDB" in p for p in informe["problemas"]))

    def test_reconstruir_desde_sql_da_los_mismos_hashes(self):
        from auditoria import mongo
        self._eventos(2, agregado_id="R2")
        original = ColeccionFalsa()
        mongo.publicar(original)
        nueva = ColeccionFalsa()  # MongoDB perdido: se reconstruye desde el outbox
        mongo.publicar(nueva, todos=True)
        self.assertEqual({k: d["integridad"]["hash"] for k, d in original.documentos.items()},
                         {k: d["integridad"]["hash"] for k, d in nueva.documentos.items()})

    def test_estado_de_la_cola(self):
        from auditoria import mongo
        self.assertEqual(mongo.estado_cola()["pendientes"], 0)
        self._eventos(2)
        self.assertEqual(mongo.estado_cola()["pendientes"], 2)


import os
import unittest


@unittest.skipUnless(os.environ.get("MONGO_URI_PRUEBAS"), "Requiere un MongoDB real: defina MONGO_URI_PRUEBAS.")
class MongoRealTests(TestCase):
    """Contra un MongoDB de verdad: validación de esquema, índices, cadena y reconstrucción."""

    def setUp(self):
        from pymongo import MongoClient
        from django.conf import settings
        from auditoria import mongo
        self.cliente = MongoClient(os.environ["MONGO_URI_PRUEBAS"], tz_aware=False)
        self.db = self.cliente["msc02_pruebas_auditoria"]
        self.cliente.drop_database(self.db.name)
        mongo.preparar(self.db, settings.MONGO_COLECCION, 2190)
        self.col = self.db[settings.MONGO_COLECCION]

    def tearDown(self):
        self.cliente.drop_database(self.db.name)

    def test_esquema_rechaza_documento_incompleto(self):
        from pymongo.errors import WriteError
        with self.assertRaises(WriteError):
            self.col.insert_one({"_id": "x" * 36, "tipo": "SIN_CAMPOS"})

    def test_indices_del_diseno(self):
        nombres = set(self.col.index_information())
        self.assertTrue({"q01_historial_decision", "q02_incidente_contingencia", "cadena_por_agregado",
                         "retencion"} <= nombres)
        self.assertEqual(self.col.index_information()["retencion"]["expireAfterSeconds"], 2190 * 86400)

    def test_publicar_verificar_alterar_y_reconstruir(self):
        from auditoria import mongo
        with transaction.atomic():
            for i in range(3):
                registrar_evento(tipo="REGLA_PRUEBA", actor="doc.ana", agregado_tipo="Regla",
                                 agregado_id="R9", payload={"n": i, "motivo": "ñandú"})
        self.assertEqual(mongo.publicar(self.col), 3)
        self.assertTrue(mongo.verificar(self.col)["aprobado"])
        q01 = self.col.find({"agregado.id": "R9"}).sort("integridad.secuencia", 1)
        self.assertEqual([d["integridad"]["secuencia"] for d in q01], [1, 2, 3])

        hashes = {d["_id"]: d["integridad"]["hash"] for d in self.col.find()}
        self.col.update_one({"integridad.secuencia": 2}, {"$set": {"detalle.n": 99}})
        self.assertFalse(mongo.verificar(self.col)["aprobado"])

        self.col.delete_many({})
        mongo.publicar(self.col, todos=True)
        self.assertEqual({d["_id"]: d["integridad"]["hash"] for d in self.col.find()}, hashes)
        self.assertTrue(mongo.verificar(self.col)["aprobado"])
