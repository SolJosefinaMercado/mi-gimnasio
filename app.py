import os
import json
import random
import hmac
import hashlib
from datetime import date, datetime, timedelta
from functools import wraps
from urllib.parse import quote
from zoneinfo import ZoneInfo

from flask import Flask, g, redirect, render_template, request, session, url_for, flash, send_from_directory, jsonify
import requests
from sqlalchemy import (
    Boolean, Column, Date, DateTime, Float, ForeignKey, Integer, MetaData, String,
    Table, Text, UniqueConstraint, create_engine, inspect, select, text,
)
from sqlalchemy.exc import IntegrityError

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

DIAS = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo"]
TZ_LOCAL = ZoneInfo("America/Argentina/Buenos_Aires")


def hoy():
    return datetime.now(TZ_LOCAL).date()

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "dev-secret-change-me")
app.permanent_session_lifetime = timedelta(days=180)
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "admin123")

def _env_limpio(nombre, default=None):
    valor = os.environ.get(nombre, default)
    return valor.strip() if valor else valor


WHATSAPP_TOKEN = _env_limpio("WHATSAPP_TOKEN")
WHATSAPP_PHONE_ID = _env_limpio("WHATSAPP_PHONE_ID")
WHATSAPP_TEMPLATE_NAME = _env_limpio("WHATSAPP_TEMPLATE_NAME", "aviso_pago")
WHATSAPP_TEMPLATE_LANG = _env_limpio("WHATSAPP_TEMPLATE_LANG", "es_AR")
WHATSAPP_VERIFY_TOKEN = _env_limpio("WHATSAPP_VERIFY_TOKEN", "valkiria-webhook")
WHATSAPP_APP_SECRET = _env_limpio("WHATSAPP_APP_SECRET")
WHATSAPP_ADMIN_TELEFONO = _env_limpio("WHATSAPP_ADMIN_TELEFONO")
WHATSAPP_ADMIN_TEMPLATE_NAME = _env_limpio("WHATSAPP_ADMIN_TEMPLATE_NAME", "notificacion_bot")
PRECIO_CLASE_PRUEBA = float(_env_limpio("PRECIO_CLASE_PRUEBA", "10000") or 10000)
WHATSAPP_TEMPLATE_GENERAL_NAME = _env_limpio("WHATSAPP_TEMPLATE_GENERAL_NAME", "aviso_general")
WHATSAPP_WABA_ID = _env_limpio("WHATSAPP_WABA_ID")
WHATSAPP_API_VERSION = _env_limpio("WHATSAPP_API_VERSION", "v25.0")
GRAPH_URL = f"https://graph.facebook.com/{WHATSAPP_API_VERSION}"

DATABASE_URL = os.environ.get("DATABASE_URL")
if DATABASE_URL:
    # Render entrega "postgres://"; lo normalizamos al dialecto psycopg (v3) de SQLAlchemy
    if DATABASE_URL.startswith("postgres://"):
        DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql+psycopg://", 1)
    elif DATABASE_URL.startswith("postgresql://"):
        DATABASE_URL = DATABASE_URL.replace("postgresql://", "postgresql+psycopg://", 1)
    engine = create_engine(DATABASE_URL, pool_pre_ping=True)
else:
    engine = create_engine(f"sqlite:///{os.path.join(BASE_DIR, 'gimnasio.db')}")

metadata = MetaData()

clientes_t = Table(
    "clientes", metadata,
    Column("id", Integer, primary_key=True),
    Column("nombre", String, nullable=False),
    Column("dni", String, nullable=False, unique=True),
    Column("telefono", String),
    Column("email", String),
    Column("activo", Boolean, nullable=False),
    Column("objetivo_semanal", Integer),
    Column("prueba_usada", Boolean, nullable=False, server_default="false"),
)

pagos_t = Table(
    "pagos", metadata,
    Column("id", Integer, primary_key=True),
    Column("cliente_id", Integer, ForeignKey("clientes.id", ondelete="CASCADE"), nullable=False),
    Column("fecha_pago", Date, nullable=False),
    Column("monto", Float, nullable=False),
    Column("dias_validez", Integer, nullable=False),
    Column("fecha_vencimiento", Date, nullable=False),
    Column("nota", String),
    Column("cupos_totales", Integer),
)

horarios_t = Table(
    "horarios", metadata,
    Column("id", Integer, primary_key=True),
    Column("dia_semana", String, nullable=False),
    Column("hora_inicio", String, nullable=False),
    Column("hora_fin", String, nullable=False),
    Column("etiqueta", String),
    Column("cupo_maximo", Integer, nullable=False),
    Column("activo", Boolean, nullable=False),
)

inscripciones_t = Table(
    "inscripciones", metadata,
    Column("id", Integer, primary_key=True),
    Column("cliente_id", Integer, ForeignKey("clientes.id", ondelete="CASCADE"), nullable=False),
    Column("horario_id", Integer, ForeignKey("horarios.id", ondelete="CASCADE"), nullable=False),
    Column("activa", Boolean, nullable=False),
    Column("semana", Date),
    UniqueConstraint("cliente_id", "horario_id"),
)

asistencias_t = Table(
    "asistencias", metadata,
    Column("id", Integer, primary_key=True),
    Column("inscripcion_id", Integer, ForeignKey("inscripciones.id", ondelete="CASCADE"), nullable=False),
    Column("fecha", Date, nullable=False),
    UniqueConstraint("inscripcion_id", "fecha"),
)

planes_t = Table(
    "planes", metadata,
    Column("id", Integer, primary_key=True),
    Column("nombre", String, nullable=False),
    Column("precio", Float, nullable=False),
)

configuracion_t = Table(
    "configuracion", metadata,
    Column("id", Integer, primary_key=True),
    Column("alias_mp", String, nullable=False),
    Column("whatsapp_numero", String, nullable=False),
)

entrenamientos_t = Table(
    "entrenamientos", metadata,
    Column("id", Integer, primary_key=True),
    Column("fecha", Date, nullable=False, unique=True),
    Column("contenido", Text, nullable=False),
)

notificaciones_t = Table(
    "notificaciones", metadata,
    Column("id", Integer, primary_key=True),
    Column("cliente_id", Integer, ForeignKey("clientes.id", ondelete="CASCADE"), nullable=False),
    Column("mensaje", String, nullable=False),
    Column("leida", Boolean, nullable=False, default=False),
    Column("fecha", Date, nullable=False),
)

EJERCICIOS_BASE = ["Sentadilla", "Press banca", "Peso muerto"]

registros_ejercicio_t = Table(
    "registros_ejercicio", metadata,
    Column("id", Integer, primary_key=True),
    Column("cliente_id", Integer, ForeignKey("clientes.id", ondelete="CASCADE"), nullable=False),
    Column("ejercicio", String, nullable=False),
    Column("fecha", Date, nullable=False),
    Column("series", Integer, nullable=False),
    Column("repeticiones", Integer, nullable=False),
    Column("porcentaje", Float),
    Column("kilos", Float, nullable=False),
    Column("rm_estimado", Float, nullable=False),
)

whatsapp_estados_t = Table(
    "whatsapp_estados", metadata,
    Column("id", Integer, primary_key=True),
    Column("fecha", DateTime, nullable=False),
    Column("wa_id", String),
    Column("estado", String, nullable=False),   # sent | delivered | read | failed
    Column("mensaje_id", String),
    Column("codigo", Integer),
    Column("detalle", Text),
)

conversaciones_whatsapp_t = Table(
    "conversaciones_whatsapp", metadata,
    Column("telefono", String, primary_key=True),
    Column("estado", String, nullable=False),
    Column("temp_nombre", String),
    Column("temp_dni", String),
    Column("temp_horarios", Text),  # JSON: lista de horario_id ofrecidos, en el orden mostrado
    Column("intentos_fallidos", Integer, nullable=False, server_default="0"),
    Column("actualizado_en", DateTime),
)

frases_t = Table(
    "frases", metadata,
    Column("id", Integer, primary_key=True),
    Column("texto", Text, nullable=False),
    Column("autor", String, nullable=False),
    Column("activa", Boolean, nullable=False, server_default="true"),
)

# Tanda inicial de la "frase del día". Se carga una sola vez, cuando se crea la tabla;
# después se administra desde /admin/frases. Son traducciones libres al castellano.
FRASES_INICIALES = [
    ("He fallado una y otra vez en mi vida. Y por eso he tenido éxito.", "Michael Jordan"),
    ("Puedo aceptar el fracaso, todos fallamos en algo. Pero no puedo aceptar no intentarlo.", "Michael Jordan"),
    ("Las últimas tres o cuatro repeticiones son las que hacen crecer el músculo. Esa zona de dolor separa a un campeón de quien no lo es.", "Arnold Schwarzenegger"),
    ("Solo los disciplinados son libres en la vida. Si no tienes disciplina, eres esclavo de tus estados de ánimo y de tus pasiones.", "Eliud Kipchoge"),
    ("La presión es un privilegio.", "Billie Jean King"),
    ("Si quieres ser el mejor, tienes que hacer cosas que otros no están dispuestos a hacer.", "Michael Phelps"),
    ("Todos tenemos sueños. Pero para convertirlos en realidad hacen falta determinación, dedicación, autodisciplina y esfuerzo.", "Jesse Owens"),
]

MINUTOS_LIMITE_RESERVA = 15


def get_db():
    if "db" not in g:
        g.db = engine.connect()
    return g.db


@app.teardown_appcontext
def close_db(exception=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def _normalizar_url(url):
    # Render y Neon entregan "postgres://" o "postgresql://"; SQLAlchemy usa el dialecto psycopg (v3)
    for prefijo in ("postgres://", "postgresql://"):
        if url.startswith(prefijo):
            return "postgresql+psycopg://" + url[len(prefijo):]
    return url


def mudar_base_si_corresponde():
    """Mudanza de base (por ejemplo, de Render a Neon) sin consola.

    Si OLD_DATABASE_URL está cargada y la base nueva (DATABASE_URL) no tiene clientes,
    copia todas las tablas de la base vieja a la nueva. La base vieja no se toca.
    Cuando el log dice que terminó, se borra OLD_DATABASE_URL en Render.
    """
    old_url = _env_limpio("OLD_DATABASE_URL")
    if not old_url:
        return
    metadata.create_all(engine)
    with engine.connect() as conn:
        if conn.execute(text("SELECT COUNT(*) FROM clientes")).scalar():
            print("[mudanza] La base nueva ya tiene datos: no se copió nada. Borrá OLD_DATABASE_URL.", flush=True)
            return
    old_engine = create_engine(_normalizar_url(old_url), pool_pre_ping=True)
    old_meta = MetaData()
    old_meta.reflect(bind=old_engine)
    copiadas = []
    with old_engine.connect() as src, engine.begin() as dst:
        # La base nueva puede tener solo lo que se carga al arrancar (frases, configuración): se limpia.
        for tabla in reversed(metadata.sorted_tables):
            dst.execute(tabla.delete())
        for tabla in metadata.sorted_tables:
            vieja = old_meta.tables.get(tabla.name)
            if vieja is None:
                continue
            columnas = [c.name for c in tabla.columns if c.name in vieja.columns]
            filas = [dict(f._mapping) for f in src.execute(select(*[vieja.c[c] for c in columnas]))]
            for inicio in range(0, len(filas), 500):
                dst.execute(tabla.insert(), filas[inicio:inicio + 500])
            copiadas.append(f"{tabla.name}: {len(filas)}")
        if engine.dialect.name == "postgresql":
            # Que los próximos IDs sigan después de los copiados
            for tabla in metadata.sorted_tables:
                pk = list(tabla.primary_key.columns)
                if len(pk) == 1 and isinstance(pk[0].type, Integer):
                    dst.execute(text(
                        f"SELECT setval(pg_get_serial_sequence('\"{tabla.name}\"', '{pk[0].name}'), "
                        f"COALESCE((SELECT MAX(\"{pk[0].name}\") FROM \"{tabla.name}\"), 1), "
                        f"(SELECT MAX(\"{pk[0].name}\") FROM \"{tabla.name}\") IS NOT NULL)"
                    ))
    old_engine.dispose()
    print("[mudanza] Datos copiados de la base vieja → " + ", ".join(copiadas), flush=True)


def init_db():
    # Se mira antes de create_all: la tanda inicial de frases se carga solo la primera vez,
    # así no reaparecen las que el admin borró.
    frases_ya_existia = "frases" in inspect(engine).get_table_names()
    metadata.create_all(engine)
    if not frases_ya_existia:
        with engine.begin() as conn:
            for texto, autor in FRASES_INICIALES:
                conn.execute(
                    text("INSERT INTO frases (texto, autor, activa) VALUES (:texto, :autor, :activa)"),
                    {"texto": texto, "autor": autor, "activa": True},
                )
    inspector = inspect(engine)
    horarios_cols = {c["name"] for c in inspector.get_columns("horarios")}
    inscripciones_cols = {c["name"] for c in inspector.get_columns("inscripciones")}
    pagos_cols = {c["name"] for c in inspector.get_columns("pagos")}
    clientes_cols = {c["name"] for c in inspector.get_columns("clientes")}
    with engine.begin() as conn:
        # Migraciones livianas para bases ya desplegadas antes de estas columnas existir.
        if "activo" not in horarios_cols:
            conn.execute(text("ALTER TABLE horarios ADD COLUMN activo BOOLEAN NOT NULL DEFAULT TRUE"))
        if "semana" not in inscripciones_cols:
            conn.execute(text("ALTER TABLE inscripciones ADD COLUMN semana DATE"))
        if "cupos_totales" not in pagos_cols:
            conn.execute(text("ALTER TABLE pagos ADD COLUMN cupos_totales INTEGER"))
        if "objetivo_semanal" not in clientes_cols:
            conn.execute(text("ALTER TABLE clientes ADD COLUMN objetivo_semanal INTEGER"))
        if "prueba_usada" not in clientes_cols:
            conn.execute(text("ALTER TABLE clientes ADD COLUMN prueba_usada BOOLEAN NOT NULL DEFAULT FALSE"))
        # Recalcula el 1RM de los registros ya guardados con la fórmula vigente (Epley),
        # para que el gráfico no mezcle dos fórmulas. Es idempotente: si ya coincide, no toca nada.
        for fila in conn.execute(
            text("SELECT id, kilos, repeticiones, rm_estimado FROM registros_ejercicio")
        ).mappings().fetchall():
            nuevo_rm = calcular_1rm(fila["kilos"], fila["repeticiones"])
            if abs(nuevo_rm - fila["rm_estimado"]) > 0.01:
                conn.execute(
                    text("UPDATE registros_ejercicio SET rm_estimado = :rm WHERE id = :id"),
                    {"rm": nuevo_rm, "id": fila["id"]},
                )
        existe = conn.execute(text("SELECT 1 FROM configuracion WHERE id = 1")).fetchone()
        if not existe:
            conn.execute(text("INSERT INTO configuracion (id, alias_mp, whatsapp_numero) VALUES (1, '', '')"))


def inicio_semana(fecha):
    # La "semana" de cupos arranca el sábado a las 00:00 (hora Argentina), no el lunes:
    # así lo que se reserva el fin de semana para el lunes cae en el mismo ciclo.
    dias_desde_sabado = (fecha.weekday() - 5) % 7
    return fecha - timedelta(days=dias_desde_sabado)


ORDEN_DESDE_SABADO = ["Sábado", "Domingo", "Lunes", "Martes", "Miércoles", "Jueves", "Viernes"]


def fecha_de_clase(semana, dia_semana):
    # Fecha calendario real de esa clase dentro del ciclo (semana = sábado que lo inicia).
    return semana + timedelta(days=ORDEN_DESDE_SABADO.index(dia_semana))


def datetime_clase(fecha_clase, hora_inicio):
    # Combina la fecha calendario de la clase con su hora de inicio ("HH:MM") en un
    # datetime con timezone, para poder compararlo contra "ahora".
    hh, mm = (int(p) for p in hora_inicio.split(":"))
    return datetime.combine(fecha_clase, datetime.min.time(), tzinfo=TZ_LOCAL).replace(hour=hh, minute=mm)


def reserva_cerrada_por_tiempo(fecha_clase, hora_inicio):
    inicio_clase = datetime_clase(fecha_clase, hora_inicio)
    ahora = datetime.now(TZ_LOCAL)
    return inicio_clase - ahora < timedelta(minutes=MINUTOS_LIMITE_RESERVA)


# ---------- Modelos livianos sobre filas de la base ----------

class Cliente:
    def __init__(self, row, proximo_vencimiento=None):
        self.id = row["id"]
        self.nombre = row["nombre"]
        self.dni = row["dni"]
        self.telefono = row["telefono"]
        self.email = row["email"]
        self.activo = bool(row["activo"])
        self.objetivo_semanal = row["objetivo_semanal"] if "objetivo_semanal" in row.keys() else None
        self.prueba_usada = bool(row["prueba_usada"]) if "prueba_usada" in row.keys() else False
        self.proximo_vencimiento = proximo_vencimiento
        self.cupos_totales = None
        self.cupos_usados = None
        self.cupos_restantes = None

    @property
    def abono_vencido(self):
        return self.proximo_vencimiento is not None and self.proximo_vencimiento < hoy()

    @property
    def abono_impago(self):
        return self.proximo_vencimiento is None or self.abono_vencido

    @property
    def sin_cupos(self):
        return self.cupos_totales is not None and self.cupos_restantes <= 0

    @property
    def puede_reservar(self):
        return not self.abono_impago and not self.sin_cupos


def _to_date(value):
    # SQL crudo vía text() no aplica el result_processor de SQLAlchemy: sqlite3
    # devuelve las columnas Date como str, mientras que psycopg2 ya entrega date.
    if value is None or isinstance(value, date):
        return value
    return date.fromisoformat(value)


def _cliente_con_vencimiento(db, row):
    ultimo = db.execute(
        text(
            "SELECT fecha_pago, fecha_vencimiento, cupos_totales FROM pagos "
            "WHERE cliente_id = :cid ORDER BY fecha_vencimiento DESC LIMIT 1"
        ),
        {"cid": row["id"]},
    ).mappings().fetchone()
    vencimiento = _to_date(ultimo["fecha_vencimiento"]) if ultimo else None
    cliente = Cliente(row, vencimiento)
    if ultimo and ultimo["cupos_totales"] is not None:
        usados = db.execute(
            text(
                "SELECT COUNT(*) AS c FROM asistencias a JOIN inscripciones i ON i.id = a.inscripcion_id "
                "WHERE i.cliente_id = :cid AND a.fecha >= :fecha_desde"
            ),
            {"cid": row["id"], "fecha_desde": _to_date(ultimo["fecha_pago"])},
        ).mappings().fetchone()["c"]
        cliente.cupos_totales = ultimo["cupos_totales"]
        cliente.cupos_usados = usados
        cliente.cupos_restantes = max(ultimo["cupos_totales"] - usados, 0)
    return cliente


def listar_clientes(db, solo_activos=False):
    query = "SELECT * FROM clientes"
    params = {}
    if solo_activos:
        query += " WHERE activo = :activo"
        params["activo"] = True
    query += " ORDER BY nombre"
    rows = db.execute(text(query), params).mappings().fetchall()
    return [_cliente_con_vencimiento(db, r) for r in rows]


def obtener_cliente_por_dni(db, dni):
    row = db.execute(text("SELECT * FROM clientes WHERE dni = :dni"), {"dni": dni}).mappings().fetchone()
    if not row:
        return None
    return _cliente_con_vencimiento(db, row)


def obtener_cliente_por_id(db, cliente_id):
    row = db.execute(text("SELECT * FROM clientes WHERE id = :id"), {"id": cliente_id}).mappings().fetchone()
    if not row:
        return None
    return _cliente_con_vencimiento(db, row)


class Horario:
    def __init__(self, row, cupo_disponible, inscripciones=None, fecha_clase=None):
        self.id = row["id"]
        self.dia_semana = row["dia_semana"]
        self.hora_inicio = row["hora_inicio"]
        self.hora_fin = row["hora_fin"]
        self.etiqueta = row["etiqueta"]
        self.cupo_maximo = row["cupo_maximo"]
        self.cupo_disponible = cupo_disponible
        self.inscripciones = inscripciones or []
        self.activo = bool(row["activo"])
        self.fecha_clase = fecha_clase

    @property
    def cerrado_por_tiempo(self):
        if not self.fecha_clase:
            return False
        return reserva_cerrada_por_tiempo(self.fecha_clase, self.hora_inicio)


def _cupo_disponible(db, horario_id, cupo_maximo, semana):
    usados = db.execute(
        text("SELECT COUNT(*) AS c FROM inscripciones WHERE horario_id = :hid AND activa = :activa AND semana = :semana"),
        {"hid": horario_id, "activa": True, "semana": semana},
    ).mappings().fetchone()["c"]
    return cupo_maximo - usados


def listar_horarios(db, dia_semana=None, con_inscripciones=False, solo_activos=True, semana=None):
    semana = semana or inicio_semana(hoy())
    query = "SELECT * FROM horarios"
    conditions = []
    params = {}
    if dia_semana:
        conditions.append("dia_semana = :dia")
        params["dia"] = dia_semana
    if solo_activos:
        conditions.append("activo = :activo")
        params["activo"] = True
    if conditions:
        query += " WHERE " + " AND ".join(conditions)
    query += " ORDER BY CASE dia_semana " + " ".join(
        f"WHEN '{d}' THEN {i}" for i, d in enumerate(DIAS)
    ) + " END, hora_inicio"
    rows = db.execute(text(query), params).mappings().fetchall()
    horarios = []
    for row in rows:
        cupo = _cupo_disponible(db, row["id"], row["cupo_maximo"], semana)
        inscripciones = []
        if con_inscripciones:
            inscripciones = listar_inscripciones_de_horario(db, row["id"], semana)
        horarios.append(Horario(row, cupo, inscripciones, fecha_de_clase(semana, row["dia_semana"])))
    return horarios


class Inscripcion:
    def __init__(self, row, cliente, horario=None):
        self.id = row["id"]
        self.cliente_id = row["cliente_id"]
        self.horario_id = row["horario_id"]
        self.activa = bool(row["activa"])
        self.cliente = cliente
        self.horario = horario


def listar_inscripciones_de_horario(db, horario_id, semana):
    rows = db.execute(
        text(
            "SELECT i.*, c.id AS c_id, c.nombre AS c_nombre, c.dni AS c_dni, c.telefono AS c_telefono, "
            "c.email AS c_email, c.activo AS c_activo "
            "FROM inscripciones i JOIN clientes c ON c.id = i.cliente_id "
            "WHERE i.horario_id = :hid AND i.semana = :semana"
        ),
        {"hid": horario_id, "semana": semana},
    ).mappings().fetchall()
    result = []
    for row in rows:
        cliente = Cliente({
            "id": row["c_id"], "nombre": row["c_nombre"], "dni": row["c_dni"],
            "telefono": row["c_telefono"], "email": row["c_email"], "activo": row["c_activo"],
        })
        result.append(Inscripcion(row, cliente))
    return result


def listar_inscripciones_de_cliente(db, cliente_id, semana):
    rows = db.execute(
        text(
            "SELECT i.*, h.*, i.id AS i_id FROM inscripciones i JOIN horarios h ON h.id = i.horario_id "
            "WHERE i.cliente_id = :cid AND i.activa = :activa AND i.semana = :semana "
            "ORDER BY CASE h.dia_semana " + " ".join(f"WHEN '{d}' THEN {n}" for n, d in enumerate(DIAS)) +
            " END, h.hora_inicio"
        ),
        {"cid": cliente_id, "activa": True, "semana": semana},
    ).mappings().fetchall()
    result = []
    for row in rows:
        horario_row = {
            "id": row["horario_id"], "dia_semana": row["dia_semana"], "hora_inicio": row["hora_inicio"],
            "hora_fin": row["hora_fin"], "etiqueta": row["etiqueta"], "cupo_maximo": row["cupo_maximo"],
            "activo": row["activo"],
        }
        horario = Horario(horario_row, cupo_disponible=None)
        insc_row = {"id": row["i_id"], "cliente_id": row["cliente_id"], "horario_id": row["horario_id"], "activa": row["activa"]}
        result.append(Inscripcion(insc_row, cliente=None, horario=horario))
    return result


class Pago:
    def __init__(self, row, cliente):
        self.id = row["id"]
        self.cliente = cliente
        self.fecha_pago = _to_date(row["fecha_pago"])
        self.monto = row["monto"]
        self.dias_validez = row["dias_validez"]
        self.fecha_vencimiento = _to_date(row["fecha_vencimiento"])
        self.nota = row["nota"]
        self.cupos_totales = row["cupos_totales"]


def listar_pagos(db, limit=20):
    rows = db.execute(
        text(
            "SELECT p.*, c.id AS c_id, c.nombre AS c_nombre, c.dni AS c_dni, c.telefono AS c_telefono, "
            "c.email AS c_email, c.activo AS c_activo, c.objetivo_semanal AS c_objetivo_semanal "
            "FROM pagos p JOIN clientes c ON c.id = p.cliente_id ORDER BY p.fecha_pago DESC, p.id DESC LIMIT :limit"
        ),
        {"limit": limit},
    ).mappings().fetchall()
    result = []
    for row in rows:
        cliente = Cliente({
            "id": row["c_id"], "nombre": row["c_nombre"], "dni": row["c_dni"],
            "telefono": row["c_telefono"], "email": row["c_email"], "activo": row["c_activo"],
            "objetivo_semanal": row["c_objetivo_semanal"],
        })
        result.append(Pago(row, cliente))
    return result


class Plan:
    def __init__(self, row):
        self.id = row["id"]
        self.nombre = row["nombre"]
        self.precio = row["precio"]


def listar_planes(db):
    rows = db.execute(text("SELECT * FROM planes ORDER BY precio")).mappings().fetchall()
    return [Plan(r) for r in rows]


class Config:
    def __init__(self, row):
        self.alias_mp = row["alias_mp"]
        self.whatsapp_numero = row["whatsapp_numero"]


def obtener_config(db):
    row = db.execute(text("SELECT * FROM configuracion WHERE id = 1")).mappings().fetchone()
    return Config(row)


def construir_whatsapp_link(numero, mensaje):
    if not numero:
        return None
    numero_limpio = "".join(ch for ch in numero if ch.isdigit())
    if not numero_limpio:
        return None
    return f"https://wa.me/{numero_limpio}?text={quote(mensaje)}"


class Entrenamiento:
    def __init__(self, row):
        self.id = row["id"]
        self.fecha = _to_date(row["fecha"])
        self.contenido = row["contenido"]


def obtener_entrenamiento(db, fecha):
    row = db.execute(text("SELECT * FROM entrenamientos WHERE fecha = :fecha"), {"fecha": fecha}).mappings().fetchone()
    return Entrenamiento(row) if row else None


def guardar_entrenamiento(db, fecha, contenido):
    existente = obtener_entrenamiento(db, fecha)
    if existente:
        db.execute(
            text("UPDATE entrenamientos SET contenido = :contenido WHERE fecha = :fecha"),
            {"contenido": contenido, "fecha": fecha},
        )
    else:
        db.execute(
            text("INSERT INTO entrenamientos (fecha, contenido) VALUES (:fecha, :contenido)"),
            {"fecha": fecha, "contenido": contenido},
        )
    db.commit()


# ---------- Frase del día ----------

class Frase:
    def __init__(self, row):
        self.id = row["id"]
        self.texto = row["texto"]
        self.autor = row["autor"]
        self.activa = bool(row["activa"])


def listar_frases(db, solo_activas=False):
    sql = "SELECT * FROM frases"
    if solo_activas:
        sql += " WHERE activa = :activa"
    sql += " ORDER BY id"
    params = {"activa": True} if solo_activas else {}
    return [Frase(r) for r in db.execute(text(sql), params).mappings().fetchall()]


def frase_del_dia(db, fecha):
    # Una frase por día, igual para todos y sin tareas programadas: el orden sale de la fecha.
    # Cada vuelta completa recorre todas las frases activas una vez, en un orden mezclado
    # (distinto en cada vuelta), así no se siente una lista fija ni se repite antes de tiempo.
    frases = listar_frases(db, solo_activas=True)
    if not frases:
        return None
    vuelta, posicion = divmod(fecha.toordinal(), len(frases))
    orden = list(range(len(frases)))
    random.Random(vuelta).shuffle(orden)
    return frases[orden[posicion]]


# ---------- Notificaciones ----------

class Notificacion:
    def __init__(self, row):
        self.id = row["id"]
        self.mensaje = row["mensaje"]
        self.leida = bool(row["leida"])
        self.fecha = _to_date(row["fecha"])


def crear_notificacion(db, cliente_id, mensaje):
    db.execute(
        text("INSERT INTO notificaciones (cliente_id, mensaje, leida, fecha) VALUES (:cid, :mensaje, :leida, :fecha)"),
        {"cid": cliente_id, "mensaje": mensaje, "leida": False, "fecha": hoy()},
    )


def listar_notificaciones_no_leidas(db, cliente_id):
    rows = db.execute(
        text(
            "SELECT * FROM notificaciones WHERE cliente_id = :cid AND leida = :leida ORDER BY id DESC"
        ),
        {"cid": cliente_id, "leida": False},
    ).mappings().fetchall()
    return [Notificacion(r) for r in rows]


def marcar_notificaciones_leidas(db, cliente_id):
    db.execute(
        text("UPDATE notificaciones SET leida = :leida WHERE cliente_id = :cid"),
        {"leida": True, "cid": cliente_id},
    )
    db.commit()


# ---------- Progreso de fuerza (1RM) ----------

# ---------- Racha de asistencia ----------

def guardar_objetivo_semanal(db, cliente_id, objetivo):
    db.execute(
        text("UPDATE clientes SET objetivo_semanal = :obj WHERE id = :cid"),
        {"obj": objetivo, "cid": cliente_id},
    )
    db.commit()


def fechas_asistencia_cliente(db, cliente_id):
    rows = db.execute(
        text(
            "SELECT a.fecha FROM asistencias a "
            "JOIN inscripciones i ON i.id = a.inscripcion_id "
            "WHERE i.cliente_id = :cid"
        ),
        {"cid": cliente_id},
    ).mappings().fetchall()
    return [_to_date(r["fecha"]) for r in rows]


def calcular_racha(fechas, objetivo):
    if not objetivo or objetivo <= 0:
        return None

    def inicio_semana_lv(f):
        return f - timedelta(days=f.weekday())

    conteo_por_semana = {}
    for f in fechas:
        semana = inicio_semana_lv(f)
        conteo_por_semana[semana] = conteo_por_semana.get(semana, 0) + 1

    hoy_d = hoy()
    semana_actual = inicio_semana_lv(hoy_d)
    semana_revisar = semana_actual - timedelta(days=7)
    racha = 0
    while conteo_por_semana.get(semana_revisar, 0) >= objetivo:
        racha += 1
        semana_revisar -= timedelta(days=7)

    return {
        "racha": racha,
        "objetivo": objetivo,
        "semana_actual_count": conteo_por_semana.get(semana_actual, 0),
    }


def calcular_1rm(kilos, repeticiones):
    # Fórmula de Epley: 1RM = kilos * (1 + repeticiones / 30).
    # Con 1 repetición el 1RM es directamente el peso levantado.
    if repeticiones <= 1:
        return kilos
    return kilos * (1 + repeticiones / 30)


def listar_ejercicios_cliente(db, cliente_id):
    rows = db.execute(
        text("SELECT DISTINCT ejercicio FROM registros_ejercicio WHERE cliente_id = :cid"),
        {"cid": cliente_id},
    ).mappings().fetchall()
    propios = [r["ejercicio"] for r in rows]
    ordenados = list(EJERCICIOS_BASE)
    for e in propios:
        if e not in ordenados:
            ordenados.append(e)
    return ordenados


def guardar_registro_ejercicio(db, cliente_id, ejercicio, series, repeticiones, porcentaje, kilos):
    rm = calcular_1rm(kilos, repeticiones)
    maximo_previo = db.execute(
        text("SELECT MAX(rm_estimado) AS m FROM registros_ejercicio WHERE cliente_id = :cid AND ejercicio = :ej"),
        {"cid": cliente_id, "ej": ejercicio},
    ).mappings().fetchone()["m"]
    es_pr = maximo_previo is None or rm > maximo_previo
    db.execute(
        text(
            "INSERT INTO registros_ejercicio (cliente_id, ejercicio, fecha, series, repeticiones, porcentaje, kilos, rm_estimado) "
            "VALUES (:cid, :ej, :f, :s, :r, :p, :k, :rm)"
        ),
        {
            "cid": cliente_id, "ej": ejercicio, "f": hoy(), "s": series, "r": repeticiones,
            "p": porcentaje, "k": kilos, "rm": rm,
        },
    )
    db.commit()
    return rm, es_pr


def historial_1rm(db, cliente_id, por_ejercicio=6):
    ejercicios = listar_ejercicios_cliente(db, cliente_id)
    resultado = {}
    for ej in ejercicios:
        rows = db.execute(
            text(
                "SELECT fecha, rm_estimado FROM registros_ejercicio "
                "WHERE cliente_id = :cid AND ejercicio = :ej ORDER BY fecha DESC, id DESC LIMIT :n"
            ),
            {"cid": cliente_id, "ej": ej, "n": por_ejercicio},
        ).mappings().fetchall()
        if rows:
            puntos = [{"fecha": _to_date(r["fecha"]), "rm": r["rm_estimado"]} for r in reversed(rows)]
            resultado[ej] = puntos
    return resultado


def _fechas_unificadas(historial):
    todas = sorted({p["fecha"] for puntos in historial.values() for p in puntos})
    return [f.strftime("%d/%m") for f in todas], todas


def series_grafico_1rm(historial):
    labels, fechas = _fechas_unificadas(historial)
    series = []
    for ejercicio, puntos in historial.items():
        por_fecha = {p["fecha"]: round(p["rm"], 1) for p in puntos}
        series.append({"ejercicio": ejercicio, "datos": [por_fecha.get(f) for f in fechas]})
    return labels, series


def formatear_telefono_whatsapp(telefono):
    # Normaliza a formato E.164 para Argentina: 54 <código de área><número>, SIN el 9.
    # A diferencia de cómo se marcan llamadas, la API de WhatsApp para números
    # argentinos no lleva el 9 después del 54 (confirmado con el propio ejemplo
    # de código que genera Meta al probar el número de destino).
    # Asume que el teléfono está cargado sin 0 inicial y sin "15" (formato moderno).
    # Si el "15" está en el medio del número no se puede sacar de forma confiable
    # sin saber el largo del código de área.
    if not telefono:
        return None
    digitos = "".join(ch for ch in telefono if ch.isdigit())
    if not digitos:
        return None
    if digitos.startswith("549"):
        # Alguien lo cargó con el 9 de más (formato de llamada); lo sacamos.
        return "54" + digitos[3:]
    if digitos.startswith("54"):
        return digitos
    if digitos.startswith("0"):
        digitos = digitos[1:]
    return "54" + digitos


_FORMATO_PLANTILLAS = {}  # plantilla -> "named" | "positional": el formato que funcionó la última vez


def _limpiar_param(texto):
    # Meta no acepta saltos de línea, tabulaciones ni varios espacios seguidos dentro de una variable.
    return " ".join(str(texto).split())


def _armar_parametros(valores, formato):
    if formato == "named":
        return [{"type": "text", "parameter_name": n, "text": _limpiar_param(t)} for n, t in valores]
    return [{"type": "text", "text": _limpiar_param(t)} for n, t in valores]


def _es_error_de_formato(resp):
    # Meta responde 132012 (formato de parámetros distinto al de la plantilla) o 132000 (cantidad distinta).
    try:
        error = resp.json().get("error", {})
    except ValueError:
        return False
    mensaje = (error.get("message") or "").lower() + " " + str(error.get("error_data", "")).lower()
    return error.get("code") in (132000, 132012) or "format" in mensaje or "number of parameters" in mensaje


def _enviar_plantilla(numero, plantilla, valores):
    """Envía una plantilla de WhatsApp. `valores` es una lista ordenada de (nombre_variable, texto).

    Según cómo se haya creado la plantilla en Meta, las variables son con nombre ({{nombre}}) o
    numeradas ({{1}}). Probamos el formato que funcionó la última vez y, si Meta avisa que el
    formato no coincide, reintentamos con el otro y recordamos cuál sirvió."""
    primero = _FORMATO_PLANTILLAS.get(plantilla, "named")
    ultimo_error = None
    for formato in (primero, "positional" if primero == "named" else "named"):
        try:
            resp = requests.post(
                f"{GRAPH_URL}/{WHATSAPP_PHONE_ID}/messages",
                headers={"Authorization": f"Bearer {WHATSAPP_TOKEN}"},
                json={
                    "messaging_product": "whatsapp",
                    "to": numero,
                    "type": "template",
                    "template": {
                        "name": plantilla,
                        "language": {"code": WHATSAPP_TEMPLATE_LANG},
                        "components": [{"type": "body", "parameters": _armar_parametros(valores, formato)}],
                    },
                },
                timeout=10,
            )
        except requests.RequestException as exc:
            app.logger.warning("WhatsApp: fallo de red: %s", exc)
            return False, str(exc)
        if resp.status_code < 400:
            _FORMATO_PLANTILLAS[plantilla] = formato
            return True, None
        app.logger.warning("WhatsApp API error %s (plantilla %s, formato %s): %s",
                           resp.status_code, plantilla, formato, resp.text[:400])
        ultimo_error = f"WhatsApp API respondió {resp.status_code}: {resp.text[:300]}"
        if not _es_error_de_formato(resp):
            return False, ultimo_error
    return False, ultimo_error


def enviar_whatsapp_pago(telefono, nombre, monto, fecha_vencimiento):
    if not (WHATSAPP_TOKEN and WHATSAPP_PHONE_ID):
        return False, "WhatsApp no está configurado (faltan WHATSAPP_TOKEN / WHATSAPP_PHONE_ID)."
    numero = formatear_telefono_whatsapp(telefono)
    if not numero:
        return False, "El cliente no tiene teléfono cargado."
    return _enviar_plantilla(numero, WHATSAPP_TEMPLATE_NAME, [
        ("nombre", nombre),
        ("monto", f"{monto:,.2f}"),
        ("vencimiento", fecha_vencimiento.strftime("%d/%m/%Y")),
    ])


def enviar_whatsapp_texto(telefono, texto):
    # Mensaje de texto libre (sin plantilla). Solo funciona dentro de la ventana de
    # 24hs desde el último mensaje que la persona nos mandó a nosotros.
    if not (WHATSAPP_TOKEN and WHATSAPP_PHONE_ID):
        return False, "WhatsApp no está configurado."
    numero = formatear_telefono_whatsapp(telefono)
    if not numero:
        return False, "Número de teléfono inválido."
    try:
        resp = requests.post(
            f"{GRAPH_URL}/{WHATSAPP_PHONE_ID}/messages",
            headers={"Authorization": f"Bearer {WHATSAPP_TOKEN}"},
            json={
                "messaging_product": "whatsapp",
                "to": numero,
                "type": "text",
                "text": {"body": texto},
            },
            timeout=10,
        )
        if resp.status_code >= 400:
            app.logger.warning("WhatsApp API error %s: %s", resp.status_code, resp.text[:400])
            return False, f"WhatsApp API respondió {resp.status_code}: {resp.text[:200]}"
        return True, None
    except requests.RequestException as exc:
        app.logger.warning("WhatsApp: fallo de red: %s", exc)
        return False, str(exc)


def enviar_whatsapp_admin(mensaje):
    # Aviso al celular personal del gimnasio (no al número de producción, que es solo API).
    if not (WHATSAPP_TOKEN and WHATSAPP_PHONE_ID and WHATSAPP_ADMIN_TELEFONO):
        return False, "Falta configurar WHATSAPP_ADMIN_TELEFONO."
    numero = formatear_telefono_whatsapp(WHATSAPP_ADMIN_TELEFONO)
    return _enviar_plantilla(numero, WHATSAPP_ADMIN_TEMPLATE_NAME, [("mensaje", mensaje)])


def enviar_whatsapp_general(telefono, mensaje):
    if not (WHATSAPP_TOKEN and WHATSAPP_PHONE_ID):
        return False, "WhatsApp no está configurado."
    numero = formatear_telefono_whatsapp(telefono)
    if not numero:
        return False, "Sin teléfono cargado."
    return _enviar_plantilla(numero, WHATSAPP_TEMPLATE_GENERAL_NAME, [("mensaje", mensaje)])


# ---------- Bot conversacional de WhatsApp (clase de prueba) ----------

MENU_PRINCIPAL = (
    "¡Hola! 👋 Bienvenido/a a Valkiria Gimnasio. ¿En qué te puedo ayudar?\n\n"
    "1️⃣ Ver horarios y precios\n"
    "2️⃣ Reservar mi clase de prueba (${:,.0f})\n"
    "3️⃣ Hablar con nosotros"
).format(PRECIO_CLASE_PRUEBA)


def obtener_conversacion(db, telefono):
    row = db.execute(
        text("SELECT * FROM conversaciones_whatsapp WHERE telefono = :t"), {"t": telefono}
    ).mappings().fetchone()
    return dict(row) if row else None


def guardar_conversacion(db, telefono, **campos):
    existente = obtener_conversacion(db, telefono)
    campos["actualizado_en"] = datetime.now(TZ_LOCAL)
    if existente:
        sets = ", ".join(f"{k} = :{k}" for k in campos)
        db.execute(text(f"UPDATE conversaciones_whatsapp SET {sets} WHERE telefono = :telefono"),
                   {**campos, "telefono": telefono})
    else:
        campos.setdefault("estado", "menu")
        campos.setdefault("intentos_fallidos", 0)
        columnas = ", ".join(["telefono"] + list(campos.keys()))
        valores = ", ".join([":telefono"] + [f":{k}" for k in campos])
        db.execute(text(f"INSERT INTO conversaciones_whatsapp ({columnas}) VALUES ({valores})"),
                   {**campos, "telefono": telefono})
    db.commit()


def _horarios_disponibles_prueba(db):
    horarios = listar_horarios(db, con_inscripciones=False)
    disponibles = [h for h in horarios if h.cupo_disponible > 0 and not h.cerrado_por_tiempo]
    return disponibles[:8]


def _texto_horarios_y_precios(db):
    config = obtener_config(db)
    planes = listar_planes(db)
    horarios = _horarios_disponibles_prueba(db)
    lineas = ["📅 Horarios con cupo esta semana:"]
    for h in horarios[:6]:
        lineas.append(f"• {h.dia_semana} {h.hora_inicio} - {h.etiqueta or 'Clase'}")
    if not horarios:
        lineas.append("Por ahora no hay cupos libres, pero escribinos igual.")
    lineas.append("")
    lineas.append("💰 Precios:")
    for p in planes:
        lineas.append(f"• {p.nombre}: ${p.precio:,.0f}")
    lineas.append(f"• Clase de prueba: ${PRECIO_CLASE_PRUEBA:,.0f}")
    lineas.append("")
    lineas.append("Escribí 2 para reservar tu clase de prueba, o 3 para hablar con nosotros.")
    return "\n".join(lineas)


def _pasar_a_humano(db, telefono, avisar_admin=True, motivo="Alguien pidió hablar con vos"):
    guardar_conversacion(db, telefono, estado="humano", intentos_fallidos=0)
    enviar_whatsapp_texto(telefono, "Dale, ya le aviso a alguien del gimnasio para que te escriba. ¡Gracias por tu paciencia!")
    if avisar_admin:
        enviar_whatsapp_admin(f"{motivo} (WhatsApp {telefono}). Respondele desde tu chat normal si tenés otro número, o coordiná por acá.")


def procesar_mensaje_entrante(db, telefono, texto, es_imagen=False):
    conv = obtener_conversacion(db, telefono)
    estado = conv["estado"] if conv else "inicio"
    texto_norm = (texto or "").strip()

    if es_imagen and estado != "humano":
        enviar_whatsapp_texto(telefono, "¡Recibimos tu comprobante! En breve lo confirmamos y activamos tu clase.")
        enviar_whatsapp_admin(f"Llegó un comprobante de pago por WhatsApp del {telefono}. Revisalo y cargá el pago en el panel.")
        return

    if estado == "humano":
        return  # el bot ya no responde en esta conversación

    if estado in ("inicio", None):
        enviar_whatsapp_texto(telefono, MENU_PRINCIPAL)
        guardar_conversacion(db, telefono, estado="menu", intentos_fallidos=0)
        return

    if estado == "menu":
        if texto_norm == "1":
            enviar_whatsapp_texto(telefono, _texto_horarios_y_precios(db))
            guardar_conversacion(db, telefono, intentos_fallidos=0)
        elif texto_norm == "2":
            cliente_existente = None
            dni_o_tel = "".join(ch for ch in telefono if ch.isdigit())
            row = db.execute(
                text("SELECT * FROM clientes WHERE telefono = :t"), {"t": dni_o_tel[-10:]}
            ).mappings().fetchone()
            if row:
                cliente_existente = Cliente(row)
            if cliente_existente and cliente_existente.prueba_usada:
                enviar_whatsapp_texto(
                    telefono,
                    "Veo que ya usaste tu clase de prueba antes 🙂. Si querés anotarte con un abono, "
                    "escribí 3 para que te ayudemos, o entrá a la web para reservar si ya sos socio/a."
                )
                guardar_conversacion(db, telefono, intentos_fallidos=0)
            else:
                enviar_whatsapp_texto(telefono, "¡Bárbaro! Para reservar tu clase de prueba necesito algunos datos. ¿Cuál es tu nombre completo?")
                guardar_conversacion(db, telefono, estado="prueba_nombre", intentos_fallidos=0)
        elif texto_norm == "3":
            _pasar_a_humano(db, telefono, motivo="Alguien pidió hablar por el menú principal")
        else:
            _reintento_o_humano(db, telefono, conv, MENU_PRINCIPAL)
        return

    if estado == "prueba_nombre":
        if len(texto_norm) < 3:
            _reintento_o_humano(db, telefono, conv, "Contame tu nombre completo, por favor 🙂")
            return
        enviar_whatsapp_texto(telefono, f"¡Gracias, {texto_norm}! Ahora pasame tu DNI (sin puntos).")
        guardar_conversacion(db, telefono, estado="prueba_dni", temp_nombre=texto_norm, intentos_fallidos=0)
        return

    if estado == "prueba_dni":
        dni = "".join(ch for ch in texto_norm if ch.isdigit())
        if len(dni) < 6:
            _reintento_o_humano(db, telefono, conv, "Ese DNI no me cierra. Pasámelo solo con números, sin puntos.")
            return
        horarios = _horarios_disponibles_prueba(db)
        if not horarios:
            enviar_whatsapp_texto(telefono, "Uy, por ahora no quedan cupos disponibles esta semana. Escribí 3 y te ayudamos a coordinar.")
            _pasar_a_humano(db, telefono, motivo="Sin cupos para clase de prueba")
            return
        lineas = ["Estos son los horarios disponibles esta semana:"]
        for i, h in enumerate(horarios, start=1):
            lineas.append(f"{i}) {h.dia_semana} {h.hora_inicio} - {h.etiqueta or 'Clase'}")
        lineas.append("\n¿Cuál te queda mejor? Respondé con el número.")
        enviar_whatsapp_texto(telefono, "\n".join(lineas))
        guardar_conversacion(
            db, telefono, estado="prueba_horario", temp_dni=dni,
            temp_horarios=json.dumps([h.id for h in horarios]), intentos_fallidos=0,
        )
        return

    if estado == "prueba_horario":
        try:
            opcion = int(texto_norm)
            ids_ofrecidos = json.loads(conv["temp_horarios"] or "[]")
            horario_id = ids_ofrecidos[opcion - 1]
        except (ValueError, IndexError):
            _reintento_o_humano(db, telefono, conv, "Respondé con el número de la lista, por favor.")
            return
        ok, resultado = _confirmar_reserva_prueba(db, telefono, conv["temp_nombre"], conv["temp_dni"], horario_id)
        if ok:
            enviar_whatsapp_texto(telefono, resultado)
            enviar_whatsapp_admin(f"Nueva reserva de clase de prueba: {conv['temp_nombre']} (DNI {conv['temp_dni']}, WhatsApp {telefono}).")
            guardar_conversacion(db, telefono, estado="inicio", intentos_fallidos=0)
        else:
            enviar_whatsapp_texto(telefono, resultado)
            guardar_conversacion(db, telefono, estado="menu", intentos_fallidos=0)
        return

    # Estado desconocido: reiniciar
    enviar_whatsapp_texto(telefono, MENU_PRINCIPAL)
    guardar_conversacion(db, telefono, estado="menu", intentos_fallidos=0)


def _reintento_o_humano(db, telefono, conv, mensaje_reintento):
    intentos = (conv["intentos_fallidos"] if conv else 0) + 1
    if intentos >= 2:
        _pasar_a_humano(db, telefono, motivo="El bot no entendió dos veces seguidas")
    else:
        enviar_whatsapp_texto(telefono, mensaje_reintento)
        guardar_conversacion(db, telefono, intentos_fallidos=intentos)


def _confirmar_reserva_prueba(db, telefono, nombre, dni, horario_id):
    horario_row = db.execute(text("SELECT * FROM horarios WHERE id = :id"), {"id": horario_id}).mappings().fetchone()
    if not horario_row:
        return False, "Ese horario ya no está disponible. Escribí 2 para volver a elegir."
    semana_actual = inicio_semana(hoy())
    cupo = _cupo_disponible(db, horario_id, horario_row["cupo_maximo"], semana_actual)
    fecha_clase = fecha_de_clase(semana_actual, horario_row["dia_semana"])
    if cupo <= 0 or reserva_cerrada_por_tiempo(fecha_clase, horario_row["hora_inicio"]):
        return False, "Justo se ocupó ese cupo. Escribí 2 para elegir otro horario."

    dni_limpio = "".join(ch for ch in dni if ch.isdigit())
    tel_limpio = "".join(ch for ch in telefono if ch.isdigit())[-10:]
    cliente = obtener_cliente_por_dni(db, dni_limpio)
    if cliente:
        db.execute(
            text("UPDATE clientes SET prueba_usada = TRUE, telefono = COALESCE(telefono, :tel) WHERE id = :id"),
            {"tel": tel_limpio, "id": cliente.id},
        )
        cliente_id = cliente.id
    else:
        result = db.execute(
            text(
                "INSERT INTO clientes (nombre, dni, telefono, activo, prueba_usada) "
                "VALUES (:nombre, :dni, :telefono, TRUE, TRUE) RETURNING id"
            ),
            {"nombre": nombre, "dni": dni_limpio, "telefono": tel_limpio},
        )
        cliente_id = result.scalar()
    db.execute(
        text(
            "INSERT INTO inscripciones (cliente_id, horario_id, activa, semana) VALUES (:c, :h, TRUE, :s) "
            "ON CONFLICT (cliente_id, horario_id) DO UPDATE SET activa = TRUE"
        ),
        {"c": cliente_id, "h": horario_id, "s": semana_actual},
    )
    db.commit()

    config = obtener_config(db)
    mensaje = (
        f"¡Listo, {nombre}! Te reservamos el {horario_row['dia_semana']} a las {horario_row['hora_inicio']}.\n\n"
        f"La clase de prueba cuesta ${PRECIO_CLASE_PRUEBA:,.0f}."
    )
    if config.alias_mp:
        mensaje += f" Alias de Mercado Pago: {config.alias_mp}."
    mensaje += " Cuando hagas la transferencia, mandanos el comprobante acá mismo y confirmamos tu lugar. ¡Te esperamos!"
    return True, mensaje


# ---------- Auth admin ----------

def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("is_admin"):
            return redirect(url_for("admin_login"))
        return view(*args, **kwargs)
    return wrapped


# ---------- Identificación de clientes (sin contraseña, solo DNI) ----------

# ---------- Integración con Valkiria Strength (app de entrenamiento) ----------
# Las dos apps comparten VALKIRIA_SHARED_SECRET. Turnos firma un link para que el cliente
# cree su cuenta en Strength con el plan de movilidad, y Strength le consulta a Turnos si la
# cuota sigue vigente (API con la misma clave).
STRENGTH_URL = os.environ.get("STRENGTH_URL", "").rstrip("/")
VALKIRIA_SHARED_SECRET = os.environ.get("VALKIRIA_SHARED_SECRET", "")
STRENGTH_LINK_MINUTOS = 30


def cliente_habilitado_strength(cliente):
    """Activo, con la cuota vigente y con teléfono: puede sumarse a la movilidad en Strength."""
    return bool(cliente and cliente.activo and not cliente.abono_impago and (cliente.telefono or "").strip())


def _firmar_strength(datos):
    import base64

    cuerpo = base64.urlsafe_b64encode(json.dumps(datos, separators=(",", ":")).encode()).decode().rstrip("=")
    firma = hmac.new(VALKIRIA_SHARED_SECRET.encode(), cuerpo.encode(), hashlib.sha256).hexdigest()
    return f"{cuerpo}.{firma}"


def link_strength(cliente):
    """Link de un solo uso (vence en 30 minutos) para crear la cuenta en Strength, o None."""
    if not (STRENGTH_URL and VALKIRIA_SHARED_SECRET and cliente_habilitado_strength(cliente)):
        return None
    vence = int((datetime.now(TZ_LOCAL) + timedelta(minutes=STRENGTH_LINK_MINUTOS)).timestamp())
    token = _firmar_strength({"c": cliente.id, "n": cliente.nombre, "t": cliente.telefono, "exp": vence})
    return f"{STRENGTH_URL}/turnos/entrar?token={quote(token)}"


def _api_strength_autorizada():
    clave = request.headers.get("Authorization", "")
    return bool(VALKIRIA_SHARED_SECRET) and hmac.compare_digest(clave, f"Bearer {VALKIRIA_SHARED_SECRET}")


def _cliente_para_strength(cliente):
    return {
        "id": cliente.id, "nombre": cliente.nombre, "telefono": cliente.telefono,
        "activo": cliente.activo, "vigente": cliente_habilitado_strength(cliente),
        "vence": cliente.proximo_vencimiento.isoformat() if cliente.proximo_vencimiento else None,
    }


@app.get("/api/strength/clientes")
def api_strength_clientes():
    """Clientes habilitados (activos, cuota vigente, con teléfono), para importarlos desde Strength."""
    if not _api_strength_autorizada():
        return jsonify({"error": "no autorizado"}), 401
    clientes = [c for c in listar_clientes(get_db(), solo_activos=True) if cliente_habilitado_strength(c)]
    return jsonify({"clientes": [_cliente_para_strength(c) for c in clientes]})


@app.get("/api/strength/clientes/<int:cliente_id>")
def api_strength_cliente(cliente_id):
    """Estado de la cuota de un cliente: Strength pausa la movilidad si no está vigente."""
    if not _api_strength_autorizada():
        return jsonify({"error": "no autorizado"}), 401
    cliente = obtener_cliente_por_id(get_db(), cliente_id)
    if cliente is None:
        return jsonify({"error": "no existe"}), 404
    return jsonify(_cliente_para_strength(cliente))


def identificar_cliente(cliente):
    session["cliente_dni"] = cliente.dni
    session.permanent = True


def cliente_de_sesion(db):
    dni = session.get("cliente_dni")
    if not dni:
        return None
    cliente = obtener_cliente_por_dni(db, dni)
    if not cliente or not cliente.activo:
        session.pop("cliente_dni", None)
        return None
    return cliente


# ---------- Rutas públicas ----------

@app.route("/sw.js")
def service_worker():
    respuesta = send_from_directory(app.static_folder, "sw.js")
    respuesta.headers["Service-Worker-Allowed"] = "/"
    respuesta.headers["Cache-Control"] = "no-cache"
    return respuesta


@app.route("/")
def index():
    db = get_db()
    horarios = listar_horarios(db, con_inscripciones=True)
    horarios_por_dia = {}
    for h in horarios:
        horarios_por_dia.setdefault(h.dia_semana, []).append(h)
    config = obtener_config(db)
    whatsapp_link = construir_whatsapp_link(
        config.whatsapp_numero, "Hola! Te escribo para enviarte el comprobante de mi pago del abono."
    )
    cliente_actual = cliente_de_sesion(db)
    notificaciones = listar_notificaciones_no_leidas(db, cliente_actual.id) if cliente_actual else []
    if notificaciones:
        marcar_notificaciones_leidas(db, cliente_actual.id)
    return render_template(
        "index.html", horarios_por_dia=horarios_por_dia, cliente_actual=cliente_actual,
        planes=listar_planes(db), config=config, whatsapp_link=whatsapp_link,
        entrenamiento_hoy=obtener_entrenamiento(db, hoy()), notificaciones=notificaciones,
        frase_hoy=frase_del_dia(db, hoy()),
    )


@app.route("/salir-cliente")
def salir_cliente():
    session.pop("cliente_dni", None)
    return redirect(url_for("index"))


@app.route("/reservar", methods=["POST"])
def reservar():
    db = get_db()
    dni = request.form.get("dni", "").strip() or session.get("cliente_dni", "")
    horario_id = request.form["horario_id"]
    semana_actual = inicio_semana(hoy())

    if not dni:
        flash("Necesitás ingresar tu DNI para reservar.", "error")
        return redirect(url_for("index"))

    cliente = obtener_cliente_por_dni(db, dni)
    if not cliente or not cliente.activo:
        flash("No encontramos un cliente activo con ese DNI. Consultá con el gimnasio.", "error")
        return redirect(url_for("index"))
    identificar_cliente(cliente)

    if cliente.abono_impago:
        flash("No se permite la reserva por abono impago o vencido.", "error")
        return redirect(url_for("index"))
    if cliente.sin_cupos:
        flash("No se permite la reserva: ya usaste todos los cupos de tu abono.", "error")
        return redirect(url_for("index"))

    horario_row = db.execute(text("SELECT * FROM horarios WHERE id = :hid"), {"hid": horario_id}).mappings().fetchone()
    if not horario_row or not horario_row["activo"]:
        flash("Ese horario ya no está disponible.", "error")
        return redirect(url_for("index"))

    fecha_clase = fecha_de_clase(semana_actual, horario_row["dia_semana"])
    if reserva_cerrada_por_tiempo(fecha_clase, horario_row["hora_inicio"]):
        flash(
            f"Ya no se puede reservar esta clase: falta menos de {MINUTOS_LIMITE_RESERVA} minutos para que empiece.",
            "error",
        )
        return redirect(url_for("index"))
    if fecha_clase > cliente.proximo_vencimiento:
        flash(
            f"No se permite la reserva: esa clase es el {fecha_clase.strftime('%d/%m/%Y')}, "
            f"posterior al vencimiento de tu abono ({cliente.proximo_vencimiento.strftime('%d/%m/%Y')}).",
            "error",
        )
        return redirect(url_for("index"))

    ya_inscripto = db.execute(
        text("SELECT 1 FROM inscripciones WHERE cliente_id = :cid AND horario_id = :hid AND activa = :activa AND semana = :semana"),
        {"cid": cliente.id, "hid": horario_id, "activa": True, "semana": semana_actual},
    ).fetchone()
    if ya_inscripto:
        flash("Ya tenés una reserva en ese horario esta semana.", "error")
        return redirect(url_for("index"))

    cupo = _cupo_disponible(db, horario_id, horario_row["cupo_maximo"], semana_actual)
    if cupo <= 0:
        flash("Ese horario ya no tiene cupo disponible.", "error")
        return redirect(url_for("index"))

    existente = db.execute(
        text("SELECT id FROM inscripciones WHERE cliente_id = :cid AND horario_id = :hid"),
        {"cid": cliente.id, "hid": horario_id},
    ).mappings().fetchone()
    if existente:
        db.execute(
            text("UPDATE inscripciones SET activa = :activa, semana = :semana WHERE id = :id"),
            {"activa": True, "semana": semana_actual, "id": existente["id"]},
        )
    else:
        db.execute(
            text("INSERT INTO inscripciones (cliente_id, horario_id, activa, semana) VALUES (:cid, :hid, :activa, :semana)"),
            {"cid": cliente.id, "hid": horario_id, "activa": True, "semana": semana_actual},
        )
    db.commit()
    flash("¡Turno reservado!", "success")
    return redirect(url_for("index"))


@app.route("/mi-cuenta")
def mi_cuenta():
    db = get_db()
    dni = request.args.get("dni", "").strip() or session.get("cliente_dni", "")
    cliente = None
    inscripciones = []
    notificaciones = []
    ejercicios = list(EJERCICIOS_BASE)
    grafico_labels, grafico_series = [], []
    racha = None
    buscado = bool(dni)
    if dni:
        cliente = obtener_cliente_por_dni(db, dni)
        if cliente:
            identificar_cliente(cliente)
            inscripciones = listar_inscripciones_de_cliente(db, cliente.id, inicio_semana(hoy()))
            notificaciones = listar_notificaciones_no_leidas(db, cliente.id)
            if notificaciones:
                marcar_notificaciones_leidas(db, cliente.id)
            ejercicios = listar_ejercicios_cliente(db, cliente.id)
            historial = historial_1rm(db, cliente.id)
            grafico_labels, grafico_series = series_grafico_1rm(historial)
            racha = calcular_racha(fechas_asistencia_cliente(db, cliente.id), cliente.objetivo_semanal)
    config = obtener_config(db)
    mensaje = (
        f"Hola! Soy {cliente.nombre} (DNI {cliente.dni}), te envío el comprobante de mi pago."
        if cliente else "Hola! Te escribo para enviarte el comprobante de mi pago del abono."
    )
    whatsapp_link = construir_whatsapp_link(config.whatsapp_numero, mensaje)
    return render_template(
        "mi_cuenta.html", dni=dni, cliente=cliente, inscripciones=inscripciones, buscado=buscado,
        racha=racha,
        planes=listar_planes(db), config=config, whatsapp_link=whatsapp_link, notificaciones=notificaciones,
        strength_link=link_strength(cliente) if cliente else None,
        ejercicios=ejercicios, grafico_labels=grafico_labels, grafico_series=grafico_series,
    )


@app.route("/mi-cuenta/objetivo", methods=["POST"])
def mi_cuenta_objetivo():
    db = get_db()
    dni = request.form.get("dni", "").strip()
    cliente = obtener_cliente_por_dni(db, dni)
    if not cliente:
        flash("No pudimos identificar tu cuenta para guardar el objetivo.", "error")
        return redirect(url_for("mi_cuenta"))
    try:
        objetivo = int(request.form["objetivo_semanal"])
    except (KeyError, ValueError):
        flash("El objetivo semanal tiene que ser un número.", "error")
        return redirect(url_for("mi_cuenta", dni=dni))
    if objetivo <= 0 or objetivo > 5:
        flash("El objetivo semanal tiene que ser entre 1 y 5 (los días hábiles del gimnasio).", "error")
        return redirect(url_for("mi_cuenta", dni=dni))
    guardar_objetivo_semanal(db, cliente.id, objetivo)
    flash(f"Objetivo actualizado: {objetivo} veces por semana.", "success")
    return redirect(url_for("mi_cuenta", dni=dni))


@app.route("/mi-cuenta/registro", methods=["POST"])
def mi_cuenta_registro():
    db = get_db()
    dni = request.form.get("dni", "").strip()
    cliente = obtener_cliente_por_dni(db, dni)
    if not cliente:
        flash("No pudimos identificar tu cuenta para guardar el registro.", "error")
        return redirect(url_for("mi_cuenta"))

    ejercicio = (request.form.get("ejercicio_otro") or request.form.get("ejercicio") or "").strip()
    try:
        series = int(request.form["series"])
        repeticiones = int(request.form["repeticiones"])
        kilos = float(request.form["kilos"])
        porcentaje_raw = request.form.get("porcentaje", "").strip()
        porcentaje = float(porcentaje_raw) if porcentaje_raw else None
    except (KeyError, ValueError):
        flash("Revisá los datos del registro: series, repeticiones y kilos tienen que ser números.", "error")
        return redirect(url_for("mi_cuenta", dni=dni))

    if not ejercicio or series <= 0 or repeticiones <= 0 or kilos <= 0:
        flash("Completá ejercicio, series, repeticiones y kilos para guardar el registro.", "error")
        return redirect(url_for("mi_cuenta", dni=dni))

    rm, es_pr = guardar_registro_ejercicio(db, cliente.id, ejercicio, series, repeticiones, porcentaje, kilos)
    if es_pr:
        flash(f"🏆 ¡Nuevo PR en {ejercicio}! 1RM estimado: {rm:.1f} kg.", "pr")
    else:
        flash(f"Registro de {ejercicio} guardado.", "success")
    return redirect(url_for("mi_cuenta", dni=dni))


@app.route("/mi-cuenta/cancelar/<int:inscripcion_id>", methods=["POST"])
def mi_cuenta_cancelar(inscripcion_id):
    db = get_db()
    dni = request.form.get("dni", "").strip()
    row = db.execute(
        text("SELECT i.id, c.dni FROM inscripciones i JOIN clientes c ON c.id = i.cliente_id WHERE i.id = :id"),
        {"id": inscripcion_id},
    ).mappings().fetchone()
    if row and row["dni"] == dni:
        db.execute(text("UPDATE inscripciones SET activa = :activa WHERE id = :id"), {"activa": False, "id": inscripcion_id})
        db.commit()
        flash("Turno cancelado.", "success")
    else:
        flash("No pudimos cancelar ese turno.", "error")
    return redirect(url_for("mi_cuenta", dni=dni))


# ---------- Auth admin ----------

@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    if request.method == "POST":
        if request.form.get("password") == ADMIN_PASSWORD:
            session["is_admin"] = True
            return redirect(url_for("admin_dashboard"))
        flash("Contraseña incorrecta.", "error")
    return render_template("admin/login.html")


@app.route("/admin/logout")
def admin_logout():
    session.pop("is_admin", None)
    return redirect(url_for("admin_login"))


MESES_CORTOS = ["Ene", "Feb", "Mar", "Abr", "May", "Jun", "Jul", "Ago", "Sep", "Oct", "Nov", "Dic"]
MESES_LARGOS = [
    "Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio",
    "Julio", "Agosto", "Septiembre", "Octubre", "Noviembre", "Diciembre",
]


def _ultimo_dia_mes(anio, mes):
    if mes == 12:
        return date(anio, 12, 31)
    return date(anio, mes + 1, 1) - timedelta(days=1)


def _primer_pago(db):
    row = db.execute(text("SELECT MIN(fecha_pago) AS f FROM pagos")).mappings().fetchone()
    return _to_date(row["f"]) if row and row["f"] else None


def resumen_ganancias(db, periodo="mes", anio_mes=None):
    if periodo not in ("semana", "mes", "anio"):
        periodo = "mes"
    hoy_d = hoy()
    buckets = []
    mes_actual = {"anio": hoy_d.year, "mes": hoy_d.month}

    if periodo == "semana":
        if anio_mes:
            yy, mm = anio_mes
        else:
            yy, mm = hoy_d.year, hoy_d.month
        ultimo_dia = _ultimo_dia_mes(yy, mm).day
        dia = 1
        n = 1
        while dia <= ultimo_dia:
            fin_semana = min(dia + 6, ultimo_dia)
            buckets.append({
                "inicio": date(yy, mm, dia), "fin": date(yy, mm, fin_semana),
                "label": f"Sem {n}",
            })
            dia += 7
            n += 1
        mes_actual = {"anio": yy, "mes": mm}
    elif periodo == "anio":
        for i in range(4, -1, -1):
            anio_b = hoy_d.year - i
            buckets.append({"inicio": date(anio_b, 1, 1), "fin": date(anio_b, 12, 31), "label": str(anio_b)})
    else:
        y, m = hoy_d.year, hoy_d.month
        for i in range(11, -1, -1):
            mm, yy = m - i, y
            while mm <= 0:
                mm += 12
                yy -= 1
            buckets.append({
                "inicio": date(yy, mm, 1), "fin": _ultimo_dia_mes(yy, mm),
                "label": f"{MESES_CORTOS[mm - 1]} {str(yy)[2:]}",
            })

    for b in buckets:
        b["total"] = 0.0

    desde = buckets[0]["inicio"] if buckets else hoy_d
    hasta = buckets[-1]["fin"] if buckets else hoy_d
    rows = db.execute(
        text("SELECT fecha_pago, monto FROM pagos WHERE fecha_pago >= :desde AND fecha_pago <= :hasta"),
        {"desde": desde, "hasta": hasta},
    ).mappings().fetchall()
    for r in rows:
        f = _to_date(r["fecha_pago"])
        for b in buckets:
            if b["inicio"] <= f <= b["fin"]:
                b["total"] += r["monto"]
                break

    total_periodo = sum(b["total"] for b in buckets)
    resultado = {
        "periodo": periodo, "buckets": buckets,
        "total_actual": total_periodo if periodo == "semana" else (buckets[-1]["total"] if buckets else 0.0),
    }

    if periodo == "semana":
        primer_pago = _primer_pago(db)
        mes_minimo = (primer_pago.year, primer_pago.month) if primer_pago else (hoy_d.year, hoy_d.month)
        mes_maximo = (hoy_d.year, hoy_d.month)
        anio_actual, mes_num = mes_actual["anio"], mes_actual["mes"]
        anio_prev, mes_prev = (anio_actual - 1, 12) if mes_num == 1 else (anio_actual, mes_num - 1)
        anio_next, mes_next = (anio_actual + 1, 1) if mes_num == 12 else (anio_actual, mes_num + 1)
        resultado["mes_actual"] = {"anio": anio_actual, "mes": mes_num, "label": f"{MESES_LARGOS[mes_num - 1]} {anio_actual}"}
        resultado["mes_prev"] = {"anio": anio_prev, "mes": mes_prev} if (anio_prev, mes_prev) >= mes_minimo else None
        resultado["mes_next"] = {"anio": anio_next, "mes": mes_next} if (anio_next, mes_next) <= mes_maximo else None

    return resultado


# ---------- Admin: dashboard ----------

@app.route("/admin")
@admin_required
def admin_dashboard():
    db = get_db()
    clientes = listar_clientes(db, solo_activos=True)
    vencidos = [c for c in clientes if c.abono_vencido]
    hoy_nombre = DIAS[hoy().weekday()]
    turnos_hoy = listar_horarios(db, dia_semana=hoy_nombre)
    periodo = request.args.get("periodo", "mes")
    anio_mes = None
    if periodo == "semana":
        try:
            anio_mes = (int(request.args["anio"]), int(request.args["mes"]))
        except (KeyError, ValueError):
            anio_mes = None
    ganancias = resumen_ganancias(db, periodo, anio_mes)
    return render_template(
        "admin/dashboard.html",
        total_clientes=len(clientes),
        vencidos=vencidos,
        hoy_nombre=hoy_nombre,
        turnos_hoy=turnos_hoy,
        ganancias=ganancias,
    )




# ---------- Estados de entrega de WhatsApp (los avisa Meta por el webhook) ----------

EXPLICACION_ERRORES_WHATSAPP = {
    131042: "Falta un método de pago en la cuenta de WhatsApp (Billing Hub, en Meta).",
    131026: "Meta no pudo entregarlo: el número no tiene WhatsApp, o no puede recibir mensajes de empresas.",
    131047: "Pasaron más de 24 hs desde que esa persona te escribió: solo se puede mandar una plantilla.",
    131049: "Meta decidió no entregarlo para cuidar la calidad de la plataforma (suele pasar con pocos envíos nuevos).",
    131050: "Esa persona pidió no recibir mensajes de la empresa.",
    131053: "Meta no pudo procesar el contenido del mensaje.",
    132015: "La plantilla está pausada por baja calidad.",
    132016: "La plantilla está deshabilitada por baja calidad.",
    130429: "Se superó el límite de envíos por segundo.",
    131056: "Demasiados mensajes seguidos al mismo número; reintentá más tarde.",
}


def registrar_estado_whatsapp(db, st):
    errores = st.get("errors") or []
    codigo, detalle = None, None
    if errores:
        e = errores[0]
        codigo = e.get("code")
        partes = [e.get("title"), (e.get("error_data") or {}).get("details") or e.get("message")]
        detalle = " — ".join(x for x in partes if x)
    db.execute(
        text(
            "INSERT INTO whatsapp_estados (fecha, wa_id, estado, mensaje_id, codigo, detalle) "
            "VALUES (:f, :w, :e, :m, :c, :d)"
        ),
        {"f": datetime.now(TZ_LOCAL).replace(tzinfo=None), "w": st.get("recipient_id"),
         "e": st.get("status") or "?", "m": st.get("id"), "c": codigo, "d": detalle},
    )
    db.execute(text(
        "DELETE FROM whatsapp_estados WHERE id NOT IN "
        "(SELECT id FROM whatsapp_estados ORDER BY id DESC LIMIT 200)"
    ))
    db.commit()
    if st.get("status") == "failed":
        app.logger.warning("WhatsApp NO entregado a %s: código %s — %s", st.get("recipient_id"), codigo, detalle)


def listar_estados_whatsapp(db, limite=15):
    rows = db.execute(
        text("SELECT * FROM whatsapp_estados ORDER BY id DESC LIMIT :n"), {"n": limite}
    ).mappings().fetchall()
    resultado = []
    for r in rows:
        fecha = r["fecha"]
        fecha_txt = fecha.strftime("%d/%m %H:%M") if hasattr(fecha, "strftime") else str(fecha)[5:16].replace("-", "/")
        resultado.append({
            "fecha": fecha_txt, "wa_id": r["wa_id"], "estado": r["estado"], "codigo": r["codigo"],
            "detalle": r["detalle"],
            "explicacion": EXPLICACION_ERRORES_WHATSAPP.get(r["codigo"]) if r["codigo"] else None,
        })
    return resultado


# ---------- Admin: diagnóstico de WhatsApp ----------

def _graph_get(ruta, params=None):
    try:
        r = requests.get(
            f"{GRAPH_URL}/{ruta}",
            headers={"Authorization": f"Bearer {WHATSAPP_TOKEN}"},
            params=params, timeout=10,
        )
        try:
            data = r.json()
        except ValueError:
            data = {"error": {"message": r.text[:300]}}
        return r.status_code, data
    except requests.RequestException as exc:
        return None, {"error": {"message": str(exc)}}


@app.route("/admin/whatsapp", methods=["GET", "POST"])
@admin_required
def admin_whatsapp():
    resultado_prueba = None
    if request.method == "POST":
        if not WHATSAPP_ADMIN_TELEFONO:
            resultado_prueba = (False, "Falta la variable WHATSAPP_ADMIN_TELEFONO en Render.")
        else:
            resultado_prueba = enviar_whatsapp_pago(WHATSAPP_ADMIN_TELEFONO, "Prueba", 1000.0, hoy())

    variables = [
        ("WHATSAPP_TOKEN", bool(WHATSAPP_TOKEN)),
        ("WHATSAPP_PHONE_ID", bool(WHATSAPP_PHONE_ID)),
        ("WHATSAPP_WABA_ID", bool(WHATSAPP_WABA_ID)),
        ("WHATSAPP_ADMIN_TELEFONO", bool(WHATSAPP_ADMIN_TELEFONO)),
    ]

    telefono = None
    if WHATSAPP_TOKEN and WHATSAPP_PHONE_ID:
        codigo, datos = _graph_get(
            WHATSAPP_PHONE_ID,
            {"fields": "display_phone_number,verified_name,quality_rating,status,name_status"},
        )
        telefono = {"codigo": codigo, "datos": datos, "ok": codigo == 200}

    plantillas, esperadas = None, []
    if WHATSAPP_TOKEN and WHATSAPP_WABA_ID:
        codigo, datos = _graph_get(
            f"{WHATSAPP_WABA_ID}/message_templates",
            {"fields": "name,language,status,category,parameter_format", "limit": 100},
        )
        if codigo != 200:  # por si esta versión de la API no conoce parameter_format
            codigo, datos = _graph_get(
                f"{WHATSAPP_WABA_ID}/message_templates",
                {"fields": "name,language,status,category", "limit": 100},
            )
        plantillas = {"codigo": codigo, "datos": datos, "ok": codigo == 200}
        lista = datos.get("data", []) if codigo == 200 else []
        for nombre, uso in [
            (WHATSAPP_TEMPLATE_NAME, "aviso de pago cargado"),
            (WHATSAPP_ADMIN_TEMPLATE_NAME, "avisos del bot hacia vos"),
            (WHATSAPP_TEMPLATE_GENERAL_NAME, "mensaje masivo a clientes"),
        ]:
            coincidencias = [t for t in lista if t.get("name") == nombre]
            exacta = [t for t in coincidencias if t.get("language") == WHATSAPP_TEMPLATE_LANG]
            esperadas.append({
                "nombre": nombre, "uso": uso,
                "existe": bool(coincidencias),
                "estado": exacta[0].get("status") if exacta else None,
                "idiomas": ", ".join(t.get("language", "?") for t in coincidencias),
                "formato": exacta[0].get("parameter_format") if exacta else None,
            })

    return render_template(
        "admin/whatsapp.html", variables=variables, telefono=telefono, plantillas=plantillas,
        esperadas=esperadas, resultado_prueba=resultado_prueba, idioma=WHATSAPP_TEMPLATE_LANG,
        estados=listar_estados_whatsapp(get_db()),
        version=WHATSAPP_API_VERSION,
    )


# ---------- Admin: mensaje masivo ----------

@app.route("/admin/mensajes", methods=["GET", "POST"])
@admin_required
def admin_mensajes():
    db = get_db()
    clientes = [c for c in listar_clientes(db, solo_activos=True) if c.telefono]
    sin_telefono = len(listar_clientes(db, solo_activos=True)) - len(clientes)

    if request.method == "POST":
        mensaje = request.form.get("mensaje", "").strip()
        if not mensaje:
            flash("Escribí el mensaje antes de enviar.", "error")
            return redirect(url_for("admin_mensajes"))
        if not (WHATSAPP_TOKEN and WHATSAPP_PHONE_ID):
            flash("WhatsApp no está configurado todavía.", "error")
            return redirect(url_for("admin_mensajes"))

        enviados, fallidos = [], []
        for c in clientes:
            ok, error = enviar_whatsapp_general(c.telefono, mensaje)
            if ok:
                enviados.append(c.nombre)
            else:
                fallidos.append(f"{c.nombre} ({error})")

        if enviados:
            flash(f"Enviado a {len(enviados)} clientes.", "success")
        if fallidos:
            flash("No se pudo enviar a: " + "; ".join(fallidos[:8]) + (" y otros más." if len(fallidos) > 8 else "."), "warning")
        return redirect(url_for("admin_mensajes"))

    return render_template("admin/mensajes.html", total_clientes=len(clientes), sin_telefono=sin_telefono)


# ---------- Admin: clientes ----------

@app.route("/admin/clientes")
@admin_required
def admin_clientes():
    db = get_db()
    return render_template("admin/clientes.html", clientes=listar_clientes(db))


@app.route("/admin/clientes/nuevo", methods=["GET", "POST"])
@admin_required
def admin_cliente_nuevo():
    if request.method == "POST":
        db = get_db()
        try:
            db.execute(
                text("INSERT INTO clientes (nombre, dni, telefono, email, activo) VALUES (:nombre, :dni, :telefono, :email, :activo)"),
                {
                    "nombre": request.form["nombre"], "dni": request.form["dni"],
                    "telefono": request.form.get("telefono"), "email": request.form.get("email"), "activo": True,
                },
            )
            db.commit()
        except IntegrityError:
            db.rollback()
            flash("Ya existe un cliente con ese DNI.", "error")
            return render_template("admin/cliente_form.html", cliente=None)
        return redirect(url_for("admin_clientes"))
    return render_template("admin/cliente_form.html", cliente=None)


@app.route("/admin/clientes/<int:cliente_id>/editar", methods=["GET", "POST"])
@admin_required
def admin_cliente_editar(cliente_id):
    db = get_db()
    if request.method == "POST":
        db.execute(
            text(
                "UPDATE clientes SET nombre = :nombre, dni = :dni, telefono = :telefono, "
                "email = :email, activo = :activo WHERE id = :id"
            ),
            {
                "nombre": request.form["nombre"], "dni": request.form["dni"], "telefono": request.form.get("telefono"),
                "email": request.form.get("email"), "activo": bool(request.form.get("activo")), "id": cliente_id,
            },
        )
        db.commit()
        return redirect(url_for("admin_clientes"))
    cliente = obtener_cliente_por_id(db, cliente_id)
    return render_template("admin/cliente_form.html", cliente=cliente)


@app.route("/admin/clientes/<int:cliente_id>/eliminar", methods=["POST"])
@admin_required
def admin_cliente_eliminar(cliente_id):
    db = get_db()
    db.execute(text("DELETE FROM clientes WHERE id = :id"), {"id": cliente_id})
    db.commit()
    return redirect(url_for("admin_clientes"))


# ---------- Admin: pagos ----------

@app.route("/admin/pagos", methods=["GET", "POST"])
@admin_required
def admin_pagos():
    db = get_db()
    if request.method == "POST":
        fecha_pago = date.fromisoformat(request.form["fecha_pago"])
        dias_validez = int(request.form["dias_validez"])
        fecha_vencimiento = fecha_pago + timedelta(days=dias_validez)
        cupos_raw = request.form.get("cupos_totales", "").strip()
        cliente_id = request.form["cliente_id"]
        monto = float(request.form["monto"])
        db.execute(
            text(
                "INSERT INTO pagos (cliente_id, fecha_pago, monto, dias_validez, fecha_vencimiento, nota, cupos_totales) "
                "VALUES (:cid, :fecha_pago, :monto, :dias_validez, :fecha_vencimiento, :nota, :cupos_totales)"
            ),
            {
                "cid": cliente_id, "fecha_pago": fecha_pago, "monto": monto,
                "dias_validez": dias_validez, "fecha_vencimiento": fecha_vencimiento, "nota": request.form.get("nota"),
                "cupos_totales": int(cupos_raw) if cupos_raw else None,
            },
        )
        crear_notificacion(
            db, cliente_id,
            f"Registramos tu pago de ${monto:,.2f}. Tu abono queda activo hasta el "
            f"{fecha_vencimiento.strftime('%d/%m/%Y')}.",
        )
        db.commit()

        cliente = obtener_cliente_por_id(db, cliente_id)
        if cliente:
            enviado, error = enviar_whatsapp_pago(cliente.telefono, cliente.nombre, monto, fecha_vencimiento)
            if not enviado:
                flash(f"Pago registrado. Aviso in-app enviado, pero el WhatsApp no se pudo mandar: {error}", "warning")

        return redirect(url_for("admin_pagos"))
    return render_template(
        "admin/pagos.html",
        clientes=listar_clientes(db, solo_activos=True),
        pagos=listar_pagos(db),
        today=hoy().isoformat(),
    )


# ---------- Admin: horarios ----------

@app.route("/admin/horarios", methods=["GET", "POST"])
@admin_required
def admin_horarios():
    db = get_db()
    if request.method == "POST":
        db.execute(
            text(
                "INSERT INTO horarios (dia_semana, hora_inicio, hora_fin, etiqueta, cupo_maximo, activo) "
                "VALUES (:dia, :inicio, :fin, :etiqueta, :cupo, :activo)"
            ),
            {
                "dia": request.form["dia_semana"], "inicio": request.form["hora_inicio"], "fin": request.form["hora_fin"],
                "etiqueta": request.form.get("etiqueta"), "cupo": int(request.form["cupo_maximo"]), "activo": True,
            },
        )
        db.commit()
        return redirect(url_for("admin_horarios"))
    return render_template("admin/horarios.html", horarios=listar_horarios(db, solo_activos=False), dias=DIAS)


@app.route("/admin/horarios/<int:horario_id>/cancelar", methods=["POST"])
@admin_required
def admin_horario_cancelar(horario_id):
    db = get_db()
    row = db.execute(text("SELECT activo FROM horarios WHERE id = :id"), {"id": horario_id}).mappings().fetchone()
    if row:
        db.execute(text("UPDATE horarios SET activo = :activo WHERE id = :id"), {"activo": not row["activo"], "id": horario_id})
        db.commit()
    return redirect(url_for("admin_horarios"))


@app.route("/admin/horarios/<int:horario_id>/eliminar", methods=["POST"])
@admin_required
def admin_horario_eliminar(horario_id):
    db = get_db()
    db.execute(text("DELETE FROM horarios WHERE id = :id"), {"id": horario_id})
    db.commit()
    return redirect(url_for("admin_horarios"))


# ---------- Admin: frases del día ----------

@app.route("/admin/frases", methods=["GET", "POST"])
@admin_required
def admin_frases():
    db = get_db()
    if request.method == "POST":
        texto = request.form.get("texto", "").strip()
        autor = request.form.get("autor", "").strip()
        if texto and autor:
            db.execute(
                text("INSERT INTO frases (texto, autor, activa) VALUES (:texto, :autor, :activa)"),
                {"texto": texto, "autor": autor, "activa": True},
            )
            db.commit()
        else:
            flash("Completá la frase y quién la dijo.")
        return redirect(url_for("admin_frases"))
    frases = listar_frases(db)
    hoy_frase = frase_del_dia(db, hoy())
    return render_template(
        "admin/frases.html", frases=frases,
        activas=sum(1 for f in frases if f.activa),
        hoy_frase_id=hoy_frase.id if hoy_frase else None,
    )


@app.route("/admin/frases/<int:frase_id>/editar", methods=["POST"])
@admin_required
def admin_frase_editar(frase_id):
    db = get_db()
    texto = request.form.get("texto", "").strip()
    autor = request.form.get("autor", "").strip()
    if texto and autor:
        db.execute(
            text("UPDATE frases SET texto = :texto, autor = :autor WHERE id = :id"),
            {"texto": texto, "autor": autor, "id": frase_id},
        )
        db.commit()
    else:
        flash("La frase y el autor no pueden quedar vacíos.")
    return redirect(url_for("admin_frases"))


@app.route("/admin/frases/<int:frase_id>/activar", methods=["POST"])
@admin_required
def admin_frase_activar(frase_id):
    db = get_db()
    row = db.execute(text("SELECT activa FROM frases WHERE id = :id"), {"id": frase_id}).mappings().fetchone()
    if row:
        db.execute(text("UPDATE frases SET activa = :activa WHERE id = :id"), {"activa": not row["activa"], "id": frase_id})
        db.commit()
    return redirect(url_for("admin_frases"))


@app.route("/admin/frases/<int:frase_id>/eliminar", methods=["POST"])
@admin_required
def admin_frase_eliminar(frase_id):
    db = get_db()
    db.execute(text("DELETE FROM frases WHERE id = :id"), {"id": frase_id})
    db.commit()
    return redirect(url_for("admin_frases"))


# ---------- Admin: asistencia ----------

@app.route("/admin/asistencia", methods=["GET", "POST"])
@admin_required
def admin_asistencia():
    db = get_db()
    fecha_sel = request.values.get("fecha") or hoy().isoformat()
    fecha_dt = date.fromisoformat(fecha_sel)
    dia_nombre = DIAS[fecha_dt.weekday()]

    if request.method == "POST":
        inscripcion_id = request.form["inscripcion_id"]
        try:
            db.execute(
                text("INSERT INTO asistencias (inscripcion_id, fecha) VALUES (:iid, :fecha)"),
                {"iid": inscripcion_id, "fecha": fecha_dt},
            )
            db.commit()
        except IntegrityError:
            db.rollback()
        return redirect(url_for("admin_asistencia", fecha=fecha_sel))

    horarios = listar_horarios(db, dia_semana=dia_nombre, con_inscripciones=True, semana=inicio_semana(fecha_dt))
    rows = db.execute(text("SELECT inscripcion_id FROM asistencias WHERE fecha = :fecha"), {"fecha": fecha_dt}).mappings().fetchall()
    asistencias_hoy = {r["inscripcion_id"] for r in rows}
    return render_template(
        "admin/asistencia.html",
        horarios=horarios,
        fecha_sel=fecha_sel,
        dia_nombre=dia_nombre,
        asistencias_hoy=asistencias_hoy,
    )


# ---------- Admin: entrenamiento del día ----------

@app.route("/admin/entrenamiento", methods=["GET", "POST"])
@admin_required
def admin_entrenamiento():
    db = get_db()
    fecha_sel = request.values.get("fecha") or hoy().isoformat()
    fecha_dt = date.fromisoformat(fecha_sel)

    if request.method == "POST":
        guardar_entrenamiento(db, fecha_dt, request.form.get("contenido", "").strip())
        return redirect(url_for("admin_entrenamiento", fecha=fecha_sel))

    return render_template(
        "admin/entrenamiento.html",
        fecha_sel=fecha_sel,
        entrenamiento=obtener_entrenamiento(db, fecha_dt),
        es_hoy=fecha_sel == hoy().isoformat(),
    )


# ---------- Admin: configuración (pago y contacto) ----------

@app.route("/admin/config", methods=["GET", "POST"])
@admin_required
def admin_config():
    db = get_db()
    if request.method == "POST":
        db.execute(
            text("UPDATE configuracion SET alias_mp = :alias, whatsapp_numero = :whatsapp WHERE id = 1"),
            {"alias": request.form.get("alias_mp", "").strip(), "whatsapp": request.form.get("whatsapp_numero", "").strip()},
        )
        db.commit()
        return redirect(url_for("admin_config"))
    return render_template("admin/config.html", config=obtener_config(db), planes=listar_planes(db))


@app.route("/admin/config/planes", methods=["POST"])
@admin_required
def admin_plan_nuevo():
    db = get_db()
    db.execute(
        text("INSERT INTO planes (nombre, precio) VALUES (:nombre, :precio)"),
        {"nombre": request.form["nombre"], "precio": float(request.form["precio"])},
    )
    db.commit()
    return redirect(url_for("admin_config"))


@app.route("/admin/config/planes/<int:plan_id>/eliminar", methods=["POST"])
@admin_required
def admin_plan_eliminar(plan_id):
    db = get_db()
    db.execute(text("DELETE FROM planes WHERE id = :id"), {"id": plan_id})
    db.commit()
    return redirect(url_for("admin_config"))


# ---------- Webhook de WhatsApp (mensajes entrantes) ----------

@app.route("/webhook/whatsapp", methods=["GET"])
def whatsapp_webhook_verificar():
    if (request.args.get("hub.mode") == "subscribe"
            and request.args.get("hub.verify_token") == WHATSAPP_VERIFY_TOKEN):
        return request.args.get("hub.challenge", ""), 200
    return "Token de verificación inválido", 403


@app.route("/webhook/whatsapp", methods=["POST"])
def whatsapp_webhook_recibir():
    if WHATSAPP_APP_SECRET:
        firma = request.headers.get("X-Hub-Signature-256", "")
        esperado = "sha256=" + hmac.new(
            WHATSAPP_APP_SECRET.encode(), request.get_data(), hashlib.sha256
        ).hexdigest()
        if not hmac.compare_digest(firma, esperado):
            return "Firma inválida", 403

    payload = request.get_json(silent=True) or {}
    try:
        for entry in payload.get("entry", []):
            for change in entry.get("changes", []):
                valor = change.get("value", {})
                for st in valor.get("statuses", []):
                    registrar_estado_whatsapp(get_db(), st)
                for mensaje in valor.get("messages", []):
                    telefono = mensaje.get("from")
                    if not telefono:
                        continue
                    db = get_db()
                    if mensaje.get("type") == "text":
                        texto = mensaje.get("text", {}).get("body", "")
                        procesar_mensaje_entrante(db, telefono, texto)
                    elif mensaje.get("type") == "image":
                        procesar_mensaje_entrante(db, telefono, "", es_imagen=True)
                    else:
                        procesar_mensaje_entrante(db, telefono, "")
    except Exception:
        app.logger.exception("Error procesando webhook de WhatsApp")
    return jsonify({"status": "ok"}), 200


mudar_base_si_corresponde()
init_db()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), debug=True)
