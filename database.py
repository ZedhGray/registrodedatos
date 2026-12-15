import os
import hashlib
import logging
import secrets
import pyodbc

# ─────────────────────────────────────────────────────────────
#  Conexión: C:\Sistema ICOM\Conexion.UDL (misma lógica del otro programa)
# ─────────────────────────────────────────────────────────────
UDL_PATH = r"C:\Sistema ICOM\Conexion.UDL"

# Prefijo único de TODAS las tablas de esta app (evita choques con ICOM)
PFX = "GarciaCajaVales_"
T_USUARIOS = PFX + "Usuarios"
T_MECANICOS = PFX + "Mecanicos"
T_VALES = PFX + "Vales"
T_MOVS = PFX + "Movimientos"
T_BITACORA = PFX + "Bitacora"

TIPOS_MOV = ("TICKET", "DEVOLUCION", "SIN_TICKET")

_udl_cache = {"mtime": None, "data": None}


def _split_initstring(text):
    parts, buf, quote = [], "", None
    for ch in text:
        if quote:
            if ch == quote:
                quote = None
            else:
                buf += ch
        elif ch in ('"', "'") and buf.endswith("="):
            quote = ch
        elif ch == ";":
            parts.append(buf)
            buf = ""
        else:
            buf += ch
    if buf:
        parts.append(buf)
    result = {}
    for p in parts:
        if "=" in p:
            k, v = p.split("=", 1)
            result[k.strip().lower()] = v.strip()
    return result


def read_udl(path=UDL_PATH):
    try:
        mtime = os.path.getmtime(path)
        if _udl_cache["mtime"] == mtime and _udl_cache["data"]:
            return _udl_cache["data"]

        with open(path, "rb") as f:
            raw = f.read()
        for enc in ("utf-16", "utf-8-sig", "cp1252"):
            try:
                text = raw.decode(enc)
                break
            except UnicodeError:
                continue
        else:
            return None

        init = ""
        for line in text.splitlines():
            line = line.strip()
            if line and not line.startswith("[") and not line.startswith(";"):
                init = line
                break

        kv = _split_initstring(init)
        data = {
            "server": kv.get("data source") or kv.get("server"),
            "database": kv.get("initial catalog") or kv.get("database"),
            "user": kv.get("user id") or kv.get("uid"),
            "password": kv.get("password") or kv.get("pwd") or "",
            "trusted": kv.get("integrated security", "").upper() in ("SSPI", "TRUE", "YES"),
        }
        if not data["server"] or not data["database"]:
            logging.error(f"UDL incompleto: {path}")
            return None

        _udl_cache["mtime"], _udl_cache["data"] = mtime, data
        return data
    except Exception as e:
        logging.warning(f"No se pudo leer el UDL ({path}): {e}")
        return None


def _best_driver():
    try:
        drivers = [d for d in pyodbc.drivers() if "SQL Server" in d]
    except Exception:
        drivers = []
    sql_drivers = sorted((d for d in drivers if d.startswith("ODBC Driver")), reverse=True)
    if sql_drivers:
        return sql_drivers[0]
    return "SQL Server" if "SQL Server" in drivers else "ODBC Driver 17 for SQL Server"


def _odbc_escape(value):
    return "{" + str(value).replace("}", "}}") + "}"


def _connect(server, database, username, password, trusted=False):
    driver = _best_driver()
    conn_str = f"DRIVER={{{driver}}};SERVER={server};DATABASE={database};"
    if trusted:
        conn_str += "Trusted_Connection=yes;"
    else:
        conn_str += f"UID={username};PWD={_odbc_escape(password)};"
    if "ODBC Driver 18" in driver:
        conn_str += "TrustServerCertificate=yes;Encrypt=no;"
    return pyodbc.connect(conn_str)


def get_db_connection():
    """Conecta usando el UDL. Devuelve None si falla."""
    udl = read_udl()
    if not udl:
        logging.error("No se pudo leer el UDL.")
        return None
    try:
        return _connect(udl["server"], udl["database"], udl["user"],
                        udl["password"], udl["trusted"])
    except pyodbc.Error as e:
        logging.error(f"Conexión por UDL falló: {e}")
        return None


# ─────────────────────────────────────────────────────────────
#  Creación de tablas (solo si no existen; nunca borra nada)
# ─────────────────────────────────────────────────────────────
_DDL_TABLAS = [
    (T_USUARIOS, f"""
        CREATE TABLE dbo.[{T_USUARIOS}] (
            IdUsuario   INT IDENTITY(1,1) PRIMARY KEY,
            Nombre      NVARCHAR(80)  NOT NULL,
            Rol         VARCHAR(10)   NOT NULL DEFAULT 'CAJERA',   -- CAJERA | ADMIN
            PinSalt     VARCHAR(32)   NOT NULL,
            PinHash     VARCHAR(64)   NOT NULL,
            Activo      BIT           NOT NULL DEFAULT 1,
            FechaAlta   DATETIME      NOT NULL DEFAULT GETDATE()
        )"""),
    (T_MECANICOS, f"""
        CREATE TABLE dbo.[{T_MECANICOS}] (
            IdMecanico  INT IDENTITY(1,1) PRIMARY KEY,
            Nombre      NVARCHAR(80)  NOT NULL,
            Activo      BIT           NOT NULL DEFAULT 1,
            FechaAlta   DATETIME      NOT NULL DEFAULT GETDATE()
        )"""),
    (T_VALES, f"""
        CREATE TABLE dbo.[{T_VALES}] (
            IdVale            INT IDENTITY(1,1) PRIMARY KEY,
            FechaHoraEntrega  DATETIME       NOT NULL DEFAULT GETDATE(),
            IdMecanico        INT            NOT NULL REFERENCES dbo.[{T_MECANICOS}](IdMecanico),
            Monto             DECIMAL(12,2)  NOT NULL CHECK (Monto > 0),
            Concepto          NVARCHAR(200)  NOT NULL,
            Referencia        NVARCHAR(100)  NULL,
            IdUsuario         INT            NOT NULL REFERENCES dbo.[{T_USUARIOS}](IdUsuario),
            Cancelado         BIT            NOT NULL DEFAULT 0,
            MotivoCancelacion NVARCHAR(200)  NULL,
            FechaCancelacion  DATETIME       NULL
        )"""),
    (T_MOVS, f"""
        CREATE TABLE dbo.[{T_MOVS}] (
            IdMov       INT IDENTITY(1,1) PRIMARY KEY,
            IdVale      INT            NOT NULL REFERENCES dbo.[{T_VALES}](IdVale),
            FechaHora   DATETIME       NOT NULL DEFAULT GETDATE(),
            Tipo        VARCHAR(12)    NOT NULL CHECK (Tipo IN ('TICKET','DEVOLUCION','SIN_TICKET')),
            Monto       DECIMAL(12,2)  NOT NULL CHECK (Monto > 0),
            FolioTicket NVARCHAR(60)   NULL,
            Proveedor   NVARCHAR(100)  NULL,
            Nota        NVARCHAR(300)  NULL,
            IdUsuario   INT            NOT NULL REFERENCES dbo.[{T_USUARIOS}](IdUsuario)
        )"""),
    (T_BITACORA, f"""
        CREATE TABLE dbo.[{T_BITACORA}] (
            IdLog       INT IDENTITY(1,1) PRIMARY KEY,
            FechaHora   DATETIME       NOT NULL DEFAULT GETDATE(),
            IdUsuario   INT            NULL,
            Accion      VARCHAR(30)    NOT NULL,
            IdVale      INT            NULL,
            Detalle     NVARCHAR(500)  NULL
        )"""),
]

# Columnas que se agregan a tablas ya existentes (si faltan)
_COLUMNAS_NUEVAS = [
    (T_VALES, "TicketEntregado",  "BIT NULL"),            # NULL=en espera, 1=sí, 0=no
    (T_VALES, "MontoGastado",     "DECIMAL(12,2) NULL"),  # NULL=sin capturar
    (T_VALES, "CambioDevuelto",   "DECIMAL(12,2) NULL"),  # NULL=sin capturar
    (T_VALES, "FechaComprobacion", "DATETIME NULL"),
]

# Triggers que bloquean modificar o borrar evidencia
_DDL_TRIGGERS = [
    (f"TR_{PFX}Movs_Inmutable", T_MOVS),
    (f"TR_{PFX}Bitacora_Inmutable", T_BITACORA),
]


def crear_tablas():
    """Crea las tablas y triggers si no existen. Devuelve (ok, mensaje)."""
    conn = get_db_connection()
    if not conn:
        return False, "No se pudo conectar a la base de datos."
    try:
        cur = conn.cursor()
        for nombre, ddl in _DDL_TABLAS:
            cur.execute("SELECT OBJECT_ID(?, 'U')", (f"dbo.{nombre}",))
            if cur.fetchone()[0] is None:
                cur.execute(ddl)
                logging.info(f"Tabla creada: {nombre}")

        # Columnas de comprobación simple (ticket sí/no, gasto real, cambio)
        for tabla, col, tipo in _COLUMNAS_NUEVAS:
            cur.execute("SELECT COL_LENGTH(?, ?)", (f"dbo.{tabla}", col))
            if cur.fetchone()[0] is None:
                cur.execute(f"ALTER TABLE dbo.[{tabla}] ADD {col} {tipo}")
                logging.info(f"Columna agregada: {tabla}.{col}")

        cur.execute(f"""
            IF NOT EXISTS (SELECT 1 FROM sys.indexes
                           WHERE name = 'IX_{PFX}Vales_Fecha'
                             AND object_id = OBJECT_ID('dbo.{T_VALES}'))
            CREATE INDEX [IX_{PFX}Vales_Fecha] ON dbo.[{T_VALES}] (FechaHoraEntrega)""")
        cur.execute(f"""
            IF NOT EXISTS (SELECT 1 FROM sys.indexes
                           WHERE name = 'IX_{PFX}Movs_Vale'
                             AND object_id = OBJECT_ID('dbo.{T_MOVS}'))
            CREATE INDEX [IX_{PFX}Movs_Vale] ON dbo.[{T_MOVS}] (IdVale)""")

        for trg, tabla in _DDL_TRIGGERS:
            cur.execute("SELECT OBJECT_ID(?, 'TR')", (f"dbo.{trg}",))
            if cur.fetchone()[0] is None:
                cur.execute(f"""
                    CREATE TRIGGER dbo.[{trg}] ON dbo.[{tabla}]
                    INSTEAD OF UPDATE, DELETE AS
                    BEGIN
                        RAISERROR('Registro protegido: no se puede modificar ni eliminar.', 16, 1);
                    END""")
        conn.commit()
        return True, "Tablas verificadas correctamente."
    except pyodbc.Error as e:
        conn.rollback()
        logging.error(f"Error creando tablas: {e}")
        return False, f"Error creando tablas: {e}"
    finally:
        conn.close()


# ─────────────────────────────────────────────────────────────
#  Utilidades
# ─────────────────────────────────────────────────────────────
def _hash_pin(pin, salt):
    return hashlib.sha256((salt + str(pin)).encode("utf-8")).hexdigest()


def _log(cur, accion, id_usuario=None, id_vale=None, detalle=None):
    cur.execute(
        f"INSERT INTO dbo.[{T_BITACORA}] (IdUsuario, Accion, IdVale, Detalle) VALUES (?,?,?,?)",
        (id_usuario, accion, id_vale, (detalle or "")[:500]),
    )


def _insert_id(cur, sql, params):
    """Ejecuta un INSERT y devuelve el IDENTITY generado.
    El INSERT y SCOPE_IDENTITY() deben ir en el MISMO batch: pyodbc manda cada
    execute() por separado (sp_executesql) y SCOPE_IDENTITY() devolvería NULL."""
    cur.execute("SET NOCOUNT ON; " + sql + "; SELECT CAST(SCOPE_IDENTITY() AS INT);", params)
    return cur.fetchone()[0]


def _run(fn, default=None):
    """Ejecuta fn(cursor) con conexión, commit y manejo de errores.
    Devuelve (ok, resultado_o_mensaje)."""
    conn = get_db_connection()
    if not conn:
        return False, "No se pudo conectar a la base de datos."
    try:
        cur = conn.cursor()
        res = fn(cur)
        conn.commit()
        return True, res
    except ValueError as e:        # errores de validación propios
        conn.rollback()
        return False, str(e)
    except pyodbc.Error as e:
        conn.rollback()
        logging.error(f"Error de base de datos: {e}")
        return False, f"Error de base de datos: {e}"
    finally:
        conn.close()


# ─────────────────────────────────────────────────────────────
#  Usuarios
# ─────────────────────────────────────────────────────────────
def crear_usuario(nombre, pin, rol="CAJERA"):
    nombre = (nombre or "").strip()
    if not nombre or not str(pin).isdigit() or len(str(pin)) < 4:
        return False, "Nombre requerido y PIN numérico de al menos 4 dígitos."

    def fn(cur):
        salt = secrets.token_hex(16)
        uid = _insert_id(
            cur,
            f"INSERT INTO dbo.[{T_USUARIOS}] (Nombre, Rol, PinSalt, PinHash) VALUES (?,?,?,?)",
            (nombre, rol, salt, _hash_pin(pin, salt)),
        )
        _log(cur, "USUARIO_ALTA", uid, None, f"{nombre} ({rol})")
        return uid
    return _run(fn)


def hay_usuarios():
    ok, res = _run(lambda c: c.execute(f"SELECT COUNT(*) FROM dbo.[{T_USUARIOS}]").fetchone()[0])
    return ok and res > 0


def listar_usuarios(solo_activos=True):
    sql = f"SELECT IdUsuario, Nombre, Rol FROM dbo.[{T_USUARIOS}]"
    if solo_activos:
        sql += " WHERE Activo = 1"
    sql += " ORDER BY Nombre"
    ok, res = _run(lambda c: c.execute(sql).fetchall())
    return res if ok else []


def validar_pin(id_usuario, pin):
    """True si el PIN corresponde al usuario."""
    def fn(cur):
        cur.execute(f"SELECT PinSalt, PinHash FROM dbo.[{T_USUARIOS}] "
                    f"WHERE IdUsuario = ? AND Activo = 1", (id_usuario,))
        row = cur.fetchone()
        if not row:
            return False
        return secrets.compare_digest(_hash_pin(pin, row[0]), row[1])
    ok, res = _run(fn)
    return bool(ok and res)


# ─────────────────────────────────────────────────────────────
#  Mecánicos
# ─────────────────────────────────────────────────────────────
def agregar_mecanico(nombre, id_usuario=None):
    nombre = (nombre or "").strip()
    if not nombre:
        return False, "El nombre es obligatorio."

    def fn(cur):
        cur.execute(f"SELECT 1 FROM dbo.[{T_MECANICOS}] WHERE Nombre = ?", (nombre,))
        if cur.fetchone():
            raise ValueError("Ya existe un mecánico con ese nombre.")
        mid = _insert_id(cur, f"INSERT INTO dbo.[{T_MECANICOS}] (Nombre) VALUES (?)", (nombre,))
        _log(cur, "MECANICO_ALTA", id_usuario, None, nombre)
        return mid
    return _run(fn)


def listar_mecanicos(solo_activos=True):
    sql = f"SELECT IdMecanico, Nombre, Activo FROM dbo.[{T_MECANICOS}]"
    if solo_activos:
        sql += " WHERE Activo = 1"
    sql += " ORDER BY Nombre"
    ok, res = _run(lambda c: c.execute(sql).fetchall())
    return res if ok else []


def cambiar_estado_mecanico(id_mecanico, activo, id_usuario=None):
    def fn(cur):
        cur.execute(f"UPDATE dbo.[{T_MECANICOS}] SET Activo = ? WHERE IdMecanico = ?",
                    (1 if activo else 0, id_mecanico))
        _log(cur, "MECANICO_ACTIVO" if activo else "MECANICO_BAJA", id_usuario, None,
             f"IdMecanico={id_mecanico}")
        return True
    return _run(fn)


# ─────────────────────────────────────────────────────────────
#  Vales
# ─────────────────────────────────────────────────────────────
def crear_vale(id_mecanico, monto, concepto, referencia, id_usuario):
    """Registra una entrega de dinero. Devuelve (ok, IdVale | mensaje)."""
    try:
        monto = round(float(monto), 2)
    except (TypeError, ValueError):
        return False, "Monto inválido."
    if monto <= 0:
        return False, "El monto debe ser mayor a cero."
    if not (concepto or "").strip():
        return False, "El concepto es obligatorio."

    def fn(cur):
        vid = _insert_id(
            cur,
            f"INSERT INTO dbo.[{T_VALES}] (IdMecanico, Monto, Concepto, Referencia, IdUsuario) "
            f"VALUES (?,?,?,?,?)",
            (id_mecanico, monto, concepto.strip(), (referencia or "").strip() or None, id_usuario),
        )
        _log(cur, "VALE_ALTA", id_usuario, vid,
             f"Mecánico={id_mecanico} Monto={monto:.2f} Concepto={concepto.strip()}")
        return vid
    return _run(fn)


# Consulta base: vale + mecánico + cajera + estado calculado
#   Pendiente = Entregado - Gastó - Cambio   (lo que aún no cuadra)
#   Estado:  EN ESPERA (falta capturar gasto/cambio o falta el ticket)
#            FALTA / SOBRA (ya capturado y no cuadra)  ·  CORRECTO (cuadra y hay ticket)
_SQL_VALES = f"""
SELECT v.IdVale, v.FechaHoraEntrega, m.Nombre AS Mecanico, v.Monto,
       v.Concepto, v.Referencia, u.Nombre AS Cajera,
       v.TicketEntregado AS Ticket,
       v.MontoGastado    AS Gastado,
       v.CambioDevuelto  AS Cambio,
       v.Monto - ISNULL(v.MontoGastado,0) - ISNULL(v.CambioDevuelto,0) AS Pendiente,
       CASE
         WHEN v.Cancelado = 1 THEN 'CANCELADO'
         WHEN v.MontoGastado IS NULL OR v.CambioDevuelto IS NULL THEN 'EN ESPERA'
         WHEN v.Monto - v.MontoGastado - v.CambioDevuelto > 0 THEN 'FALTA'
         WHEN v.Monto - v.MontoGastado - v.CambioDevuelto < 0 THEN 'SOBRA'
         WHEN ISNULL(v.TicketEntregado,0) = 1 THEN 'CORRECTO'
         ELSE 'EN ESPERA'
       END AS Estado,
       v.IdMecanico, v.Cancelado, v.MotivoCancelacion
FROM dbo.[{T_VALES}] v
JOIN dbo.[{T_MECANICOS}] m ON m.IdMecanico = v.IdMecanico
JOIN dbo.[{T_USUARIOS}]  u ON u.IdUsuario  = v.IdUsuario
"""


def registrar_comprobacion(id_vale, ticket, gastado, cambio, id_usuario):
    """Guarda los 3 datos del vale. ticket: 1 sí / 0 no / None en espera.
    gastado y cambio: número o None (aún sin capturar). Se puede corregir después."""
    if ticket not in (None, 0, 1):
        return False, "Valor de ticket inválido."
    try:
        gastado = None if gastado is None else round(float(gastado), 2)
        cambio = None if cambio is None else round(float(cambio), 2)
    except (TypeError, ValueError):
        return False, "Monto inválido."
    if (gastado is not None and gastado < 0) or (cambio is not None and cambio < 0):
        return False, "Los montos no pueden ser negativos."

    def fn(cur):
        nonlocal cambio
        cur.execute(f"SELECT Cancelado, Monto FROM dbo.[{T_VALES}] WITH (UPDLOCK) WHERE IdVale = ?", (id_vale,))
        row = cur.fetchone()
        if not row:
            raise ValueError("El vale no existe.")
        if row[0]:
            raise ValueError("El vale está cancelado.")
        # Si gastó todo lo entregado, el cambio es 0 y no hace falta capturarlo
        if cambio is None and gastado is not None and abs(gastado - float(row[1])) < 0.005:
            cambio = 0.0
        cur.execute(
            f"UPDATE dbo.[{T_VALES}] SET TicketEntregado = ?, MontoGastado = ?, "
            f"CambioDevuelto = ?, FechaComprobacion = GETDATE() WHERE IdVale = ?",
            (ticket, gastado, cambio, id_vale),
        )
        t = {None: "en espera", 1: "sí", 0: "no"}[ticket]
        _log(cur, "VALE_COMPROBACION", id_usuario, id_vale,
             f"Ticket={t} Gastó={'-' if gastado is None else f'{gastado:.2f}'} "
             f"Cambio={'-' if cambio is None else f'{cambio:.2f}'}")
        return True
    return _run(fn)


def obtener_vale(id_vale):
    ok, res = _run(lambda c: c.execute(_SQL_VALES + " WHERE v.IdVale = ?", (id_vale,)).fetchone())
    return res if ok else None


def listar_vales(fecha_desde=None, fecha_hasta=None, id_mecanico=None, estado=None):
    """fecha_* son date/datetime; el rango incluye todo el día 'hasta'."""
    where, params = [], []
    if fecha_desde:
        where.append("CAST(v.FechaHoraEntrega AS DATE) >= ?")
        params.append(fecha_desde)
    if fecha_hasta:
        where.append("CAST(v.FechaHoraEntrega AS DATE) <= ?")
        params.append(fecha_hasta)
    if id_mecanico:
        where.append("v.IdMecanico = ?")
        params.append(id_mecanico)
    sql = _SQL_VALES
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY v.FechaHoraEntrega DESC"
    ok, res = _run(lambda c: c.execute(sql, params).fetchall())
    rows = res if ok else []
    if estado:
        rows = [r for r in rows if r.Estado == estado]
    return rows


def vales_pendientes(id_mecanico=None):
    """Vales que aún no están en verde (en espera, falta o sobra), más antiguos primero."""
    sql = _SQL_VALES + " WHERE v.Cancelado = 0"
    params = []
    if id_mecanico:
        sql += " AND v.IdMecanico = ?"
        params.append(id_mecanico)
    sql += " ORDER BY v.FechaHoraEntrega ASC"
    ok, res = _run(lambda c: c.execute(sql, params).fetchall())
    return [r for r in res if r.Estado != "CORRECTO"] if ok else []


def cancelar_vale(id_vale, motivo, id_usuario):
    if not (motivo or "").strip():
        return False, "El motivo de cancelación es obligatorio."

    def fn(cur):
        cur.execute(f"SELECT Cancelado, TicketEntregado, MontoGastado, CambioDevuelto "
                    f"FROM dbo.[{T_VALES}] WHERE IdVale = ?", (id_vale,))
        row = cur.fetchone()
        if not row:
            raise ValueError("El vale no existe.")
        if row[0]:
            raise ValueError("El vale ya estaba cancelado.")
        if row[1] is not None or row[2] is not None or row[3] is not None:
            raise ValueError("El vale ya tiene datos de comprobación; no se puede cancelar.")
        cur.execute(
            f"UPDATE dbo.[{T_VALES}] SET Cancelado = 1, MotivoCancelacion = ?, "
            f"FechaCancelacion = GETDATE() WHERE IdVale = ?",
            (motivo.strip(), id_vale),
        )
        _log(cur, "VALE_CANCELADO", id_usuario, id_vale, motivo.strip())
        return True
    return _run(fn)


# ─────────────────────────────────────────────────────────────
#  Movimientos (comprobaciones)
# ─────────────────────────────────────────────────────────────
def folio_ticket_existe(folio, proveedor=None):
    """Devuelve el IdVale donde ya se usó ese folio (o None) para avisar duplicados."""
    folio = (folio or "").strip()
    if not folio:
        return None
    sql = f"SELECT TOP 1 IdVale FROM dbo.[{T_MOVS}] WHERE Tipo='TICKET' AND FolioTicket = ?"
    params = [folio]
    if proveedor and proveedor.strip():
        sql += " AND Proveedor = ?"
        params.append(proveedor.strip())
    ok, res = _run(lambda c: c.execute(sql, params).fetchone())
    return res[0] if ok and res else None


def registrar_movimiento(id_vale, tipo, monto, id_usuario,
                         folio_ticket=None, proveedor=None, nota=None):
    """Registra ticket / devolución / gasto sin ticket contra un vale."""
    if tipo not in TIPOS_MOV:
        return False, "Tipo de movimiento inválido."
    try:
        monto = round(float(monto), 2)
    except (TypeError, ValueError):
        return False, "Monto inválido."
    if monto <= 0:
        return False, "El monto debe ser mayor a cero."
    if tipo == "TICKET" and not (folio_ticket or "").strip():
        return False, "El folio del ticket es obligatorio."
    if tipo == "SIN_TICKET" and not (nota or "").strip():
        return False, "Para un gasto sin ticket la nota es obligatoria."

    def fn(cur):
        cur.execute(f"SELECT Monto, Cancelado FROM dbo.[{T_VALES}] WITH (UPDLOCK) "
                    f"WHERE IdVale = ?", (id_vale,))
        v = cur.fetchone()
        if not v:
            raise ValueError("El vale no existe.")
        if v.Cancelado:
            raise ValueError("El vale está cancelado.")
        cur.execute(f"SELECT ISNULL(SUM(Monto),0) FROM dbo.[{T_MOVS}] WHERE IdVale = ?", (id_vale,))
        comprobado = float(cur.fetchone()[0])
        pendiente = round(float(v.Monto) - comprobado, 2)
        if monto > pendiente + 0.001:
            raise ValueError(f"El monto (${monto:,.2f}) excede lo pendiente del vale (${pendiente:,.2f}).")
        mid = _insert_id(
            cur,
            f"INSERT INTO dbo.[{T_MOVS}] (IdVale, Tipo, Monto, FolioTicket, Proveedor, Nota, IdUsuario) "
            f"VALUES (?,?,?,?,?,?,?)",
            (id_vale, tipo, monto,
             (folio_ticket or "").strip() or None,
             (proveedor or "").strip() or None,
             (nota or "").strip() or None,
             id_usuario),
        )
        _log(cur, f"MOV_{tipo}", id_usuario, id_vale,
             f"Monto={monto:.2f} Folio={folio_ticket or ''} Prov={proveedor or ''} Nota={nota or ''}")
        return mid
    return _run(fn)


def listar_movimientos(id_vale):
    sql = (f"SELECT mv.IdMov, mv.FechaHora, mv.Tipo, mv.Monto, mv.FolioTicket, "
           f"mv.Proveedor, mv.Nota, u.Nombre AS Cajera "
           f"FROM dbo.[{T_MOVS}] mv JOIN dbo.[{T_USUARIOS}] u ON u.IdUsuario = mv.IdUsuario "
           f"WHERE mv.IdVale = ? ORDER BY mv.FechaHora")
    ok, res = _run(lambda c: c.execute(sql, (id_vale,)).fetchall())
    return res if ok else []


# ─────────────────────────────────────────────────────────────
#  Cierre del día
# ─────────────────────────────────────────────────────────────
def resumen_cierre(fecha):
    """Resumen por mecánico de los vales entregados en `fecha` (date).
    Devuelve (filas_por_mecanico, totales_dict)."""
    sql = f"""
    SELECT Mecanico,
           COUNT(*)                 AS Vales,
           SUM(Monto)               AS Entregado,
           SUM(ISNULL(Gastado,0))   AS Gastado,
           SUM(ISNULL(Cambio,0))    AS Cambio,
           SUM(CASE WHEN Pendiente > 0 THEN Pendiente ELSE 0 END) AS Pendiente
    FROM ({_SQL_VALES} WHERE CAST(v.FechaHoraEntrega AS DATE) = ? AND v.Cancelado = 0) x
    GROUP BY Mecanico
    ORDER BY Mecanico
    """
    ok, rows = _run(lambda c: c.execute(sql, (fecha,)).fetchall())
    rows = rows if ok else []
    tot = {k: 0.0 for k in ("Entregado", "Gastado", "Cambio", "Pendiente")}
    tot["Vales"] = 0
    for r in rows:
        tot["Vales"] += r.Vales
        for k in ("Entregado", "Gastado", "Cambio", "Pendiente"):
            tot[k] += float(getattr(r, k) or 0)
    return rows, tot


def listar_bitacora(fecha_desde=None, fecha_hasta=None, id_vale=None):
    where, params = [], []
    if fecha_desde:
        where.append("CAST(b.FechaHora AS DATE) >= ?")
        params.append(fecha_desde)
    if fecha_hasta:
        where.append("CAST(b.FechaHora AS DATE) <= ?")
        params.append(fecha_hasta)
    if id_vale:
        where.append("b.IdVale = ?")
        params.append(id_vale)
    sql = (f"SELECT b.IdLog, b.FechaHora, ISNULL(u.Nombre,'-') AS Usuario, b.Accion, b.IdVale, b.Detalle "
           f"FROM dbo.[{T_BITACORA}] b LEFT JOIN dbo.[{T_USUARIOS}] u ON u.IdUsuario = b.IdUsuario")
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY b.FechaHora DESC"
    ok, res = _run(lambda c: c.execute(sql, params).fetchall())
    return res if ok else []


# ─────────────────────────────────────────────────────────────
#  Cajera única (sin login): se crea sola la primera vez
# ─────────────────────────────────────────────────────────────
def asegurar_usuario_cajera():
    """Devuelve el IdUsuario de la cajera; la crea si no existe. (ok, id | mensaje)"""
    def fn(cur):
        cur.execute(f"SELECT TOP 1 IdUsuario FROM dbo.[{T_USUARIOS}] ORDER BY IdUsuario")
        row = cur.fetchone()
        if row:
            return row[0]
        salt = secrets.token_hex(16)
        uid = _insert_id(
            cur,
            f"INSERT INTO dbo.[{T_USUARIOS}] (Nombre, Rol, PinSalt, PinHash) VALUES (?,?,?,?)",
            ("Cajera", "CAJERA", salt, _hash_pin(secrets.token_hex(8), salt)),
        )
        _log(cur, "USUARIO_ALTA", uid, None, "Cajera (automático)")
        return uid
    return _run(fn)