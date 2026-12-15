import sys
import logging
from datetime import date

from PyQt6.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QHBoxLayout, QFormLayout, QPushButton,
    QLabel, QTableWidget, QTableWidgetItem, QMessageBox, QLineEdit, QComboBox,
    QDialog, QDateEdit, QDoubleSpinBox, QInputDialog, QHeaderView, QAbstractItemView,
)
from PyQt6.QtCore import Qt, QDate
from PyQt6.QtGui import QColor, QFont

import database as db

VERSION = "v1.0"

COLOR_CORRECTO = QColor(200, 240, 200)   # verde suave: cuadra y entregó ticket
COLOR_ESPERA = QColor(255, 245, 170)     # amarillo: en espera de ticket / gasto / cambio
COLOR_FALTA = QColor(255, 205, 205)      # rojo suave: no cuadra (falta o sobra dinero)
COLOR_CANCELADO = QColor(215, 215, 215)


def money(v):
    return f"${float(v or 0):,.2f}"


def parse_monto(texto):
    """'' -> None (sin capturar). Devuelve float >= 0 o lanza ValueError."""
    t = (texto or "").replace("$", "").replace(",", "").strip()
    if not t:
        return None
    v = float(t)
    if v < 0:
        raise ValueError("negativo")
    return round(v, 2)


def evaluar(monto, ticket, gastado, cambio):
    """Misma lógica que el estado calculado en SQL. Devuelve (estado, color, mensaje)."""
    monto = float(monto)
    if cambio is None and gastado is not None and abs(gastado - monto) < 0.005:
        cambio = 0.0   # gastó todo: no hay cambio que capturar
    if gastado is None or cambio is None:
        if gastado is None and cambio is None:
            msg = "En espera: aún no se captura cuánto gastó ni cuánto cambio regresó."
        elif cambio is None:
            msg = (f"En espera del cambio. Si gastó {money(gastado)}, "
                   f"debería regresar {money(monto - gastado)}.")
        else:
            msg = "En espera: falta capturar cuánto gastó realmente."
        return "EN ESPERA", COLOR_ESPERA, msg
    diff = round(monto - gastado - cambio, 2)
    if diff > 0:
        return "FALTA", COLOR_FALTA, f"Faltan {money(diff)}"
    if diff < 0:
        return "SOBRA", COLOR_FALTA, f"Sobran {money(-diff)} (revisa los montos)"
    if ticket == 1:
        return "CORRECTO", COLOR_CORRECTO, "Todo cuadra y entregó el ticket ✔"
    return "EN ESPERA", COLOR_ESPERA, "El dinero cuadra, pero falta que entregue el ticket."


class TablaProporcional(QTableWidget):
    """Tabla cuyas columnas se reparten el ancho disponible según pesos."""

    def __init__(self, columnas, pesos, parent=None):
        super().__init__(0, len(columnas), parent)
        self.pesos = pesos
        self.setHorizontalHeaderLabels(columnas)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setWordWrap(False)
        self.setTextElideMode(Qt.TextElideMode.ElideRight)
        f = QFont()
        f.setPointSize(11)
        self.setFont(f)
        hh = self.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        hh.setStretchLastSection(False)
        hh.setMinimumHeight(40)
        hh.setStyleSheet("QHeaderView::section { padding: 8px 10px; font-weight: bold; }")
        vh = self.verticalHeader()
        vh.setVisible(False)
        vh.setDefaultSectionSize(44)

    def ajustar(self):
        total = sum(self.pesos)
        ancho = self.viewport().width() - 2
        for i, p in enumerate(self.pesos):
            self.setColumnWidth(i, int(ancho * p / total))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.ajustar()

    def showEvent(self, e):
        super().showEvent(e)
        self.ajustar()


def make_money_spin():
    s = QDoubleSpinBox()
    s.setRange(0.00, 1_000_000.00)
    s.setDecimals(2)
    s.setPrefix("$ ")
    s.setGroupSeparatorShown(True)
    return s


# ─────────────────────────────────────────────────────────────
#  Nueva entrega de dinero
# ─────────────────────────────────────────────────────────────
class NuevaEntregaDialog(QDialog):
    def __init__(self, id_usuario, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Nueva entrega de dinero")
        self.setModal(True)
        self.setMinimumWidth(420)
        self.id_usuario = id_usuario

        form = QFormLayout()

        row = QHBoxLayout()
        self.cmb_mecanico = QComboBox()
        btn_nuevo = QPushButton("+ Nuevo")
        btn_nuevo.clicked.connect(self.nuevo_mecanico)
        row.addWidget(self.cmb_mecanico, 1)
        row.addWidget(btn_nuevo)
        form.addRow("Mecánico:", row)

        self.spin_monto = make_money_spin()
        form.addRow("Monto entregado:", self.spin_monto)

        self.txt_concepto = QLineEdit()
        self.txt_concepto.setPlaceholderText("Ej. Balatas para Tsuru")
        form.addRow("Para qué:", self.txt_concepto)

        self.txt_ref = QLineEdit()
        self.txt_ref.setPlaceholderText("Opcional: placas, orden, cliente")
        form.addRow("Referencia:", self.txt_ref)

        btns = QHBoxLayout()
        ok = QPushButton("Guardar entrega")
        ok.clicked.connect(self.guardar)
        cancel = QPushButton("Cancelar")
        cancel.clicked.connect(self.reject)
        btns.addStretch()
        btns.addWidget(ok)
        btns.addWidget(cancel)

        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addLayout(btns)

        self.cargar_mecanicos()

    def cargar_mecanicos(self, seleccionar=None):
        self.cmb_mecanico.clear()
        for m in db.listar_mecanicos():
            self.cmb_mecanico.addItem(m.Nombre, m.IdMecanico)
        if seleccionar:
            i = self.cmb_mecanico.findData(seleccionar)
            if i >= 0:
                self.cmb_mecanico.setCurrentIndex(i)

    def nuevo_mecanico(self):
        nombre, ok = QInputDialog.getText(self, "Nuevo mecánico", "Nombre del mecánico:")
        if not ok or not nombre.strip():
            return
        ok, res = db.agregar_mecanico(nombre, self.id_usuario)
        if ok:
            self.cargar_mecanicos(seleccionar=res)
        else:
            QMessageBox.warning(self, "Mecánico", str(res))

    def guardar(self):
        if self.cmb_mecanico.currentIndex() < 0:
            QMessageBox.warning(self, "Falta dato", "Elige o agrega un mecánico.")
            return
        if self.spin_monto.value() <= 0:
            QMessageBox.warning(self, "Falta dato", "Captura el monto entregado.")
            return
        if not self.txt_concepto.text().strip():
            QMessageBox.warning(self, "Falta dato", "Captura para qué es el dinero.")
            return

        ok, res = db.crear_vale(
            self.cmb_mecanico.currentData(), self.spin_monto.value(),
            self.txt_concepto.text(), self.txt_ref.text(), self.id_usuario,
        )
        if ok:
            self.id_vale = res
            self.accept()
        else:
            QMessageBox.critical(self, "Error", str(res))


# ─────────────────────────────────────────────────────────────
#  Comprobar un vale: ¿trajo ticket?, ¿cuánto gastó?, ¿cuánto cambio regresó?
# ─────────────────────────────────────────────────────────────
class ComprobarDialog(QDialog):
    def __init__(self, id_vale, id_usuario, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Comprobar vale #{id_vale}")
        self.setModal(True)
        self.resize(620, 560)
        self.id_vale = id_vale
        self.id_usuario = id_usuario

        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 22, 24, 22)
        lay.setSpacing(16)

        self.lbl_info = QLabel()
        self.lbl_info.setWordWrap(True)
        f = QFont()
        f.setPointSize(11)
        self.lbl_info.setFont(f)
        lay.addWidget(self.lbl_info)

        self.form_widget = QWidget()
        form = QFormLayout(self.form_widget)
        form.setContentsMargins(0, 0, 0, 0)
        form.setVerticalSpacing(14)
        form.setHorizontalSpacing(16)
        self.form_widget.setFont(f)

        self.cmb_ticket = QComboBox()
        self.cmb_ticket.addItem("En espera (aún no lo entrega)", None)
        self.cmb_ticket.addItem("Sí, entregó el ticket", 1)
        self.cmb_ticket.addItem("No trajo ticket", 0)
        self.cmb_ticket.setMinimumHeight(34)
        form.addRow("¿Entregó ticket?", self.cmb_ticket)

        self.txt_gastado = QLineEdit()
        self.txt_gastado.setPlaceholderText("En espera")
        self.txt_gastado.setMinimumHeight(34)
        form.addRow("¿Cuánto gastó realmente?  $", self.txt_gastado)

        self.txt_cambio = QLineEdit()
        self.txt_cambio.setPlaceholderText("En espera (0 si no sobró nada)")
        self.txt_cambio.setMinimumHeight(34)
        form.addRow("¿Cuánto cambio regresó?  $", self.txt_cambio)
        lay.addWidget(self.form_widget)

        self.lbl_resultado = QLabel()
        self.lbl_resultado.setWordWrap(True)
        self.lbl_resultado.setMinimumHeight(80)
        self.lbl_resultado.setAlignment(Qt.AlignmentFlag.AlignCenter)
        fr = QFont()
        fr.setPointSize(13)
        fr.setBold(True)
        self.lbl_resultado.setFont(fr)
        lay.addWidget(self.lbl_resultado)

        lay.addStretch()

        bottom = QHBoxLayout()
        self.btn_cancelar_vale = QPushButton("Cancelar este vale")
        self.btn_cancelar_vale.clicked.connect(self.cancelar_vale)
        self.btn_guardar = QPushButton("Guardar")
        self.btn_guardar.setMinimumHeight(38)
        self.btn_guardar.setDefault(True)
        self.btn_guardar.clicked.connect(self.guardar)
        btn_cerrar = QPushButton("Cerrar")
        btn_cerrar.setMinimumHeight(38)
        btn_cerrar.clicked.connect(self.reject)
        bottom.addWidget(self.btn_cancelar_vale)
        bottom.addStretch()
        bottom.addWidget(self.btn_guardar)
        bottom.addWidget(btn_cerrar)
        lay.addLayout(bottom)

        self.cmb_ticket.currentIndexChanged.connect(self.actualizar_resultado)
        self.txt_gastado.textChanged.connect(self.actualizar_resultado)
        self.txt_cambio.textChanged.connect(self.actualizar_resultado)

        self.refrescar()

    def leer_valores(self):
        """(ticket, gastado, cambio). Lanza ValueError si hay un monto inválido."""
        return (self.cmb_ticket.currentData(),
                parse_monto(self.txt_gastado.text()),
                parse_monto(self.txt_cambio.text()))

    def actualizar_resultado(self):
        try:
            ticket, gastado, cambio = self.leer_valores()
        except ValueError:
            self.lbl_resultado.setText("Escribe solo números (sin letras ni negativos).")
            self.lbl_resultado.setStyleSheet(
                "background:#eeeeee; color:black; border-radius:8px; padding:12px;")
            return
        gasto_total = gastado is not None and abs(gastado - float(self.vale.Monto)) < 0.005
        self.txt_cambio.setPlaceholderText(
            "No hace falta: gastó todo" if gasto_total else "En espera (0 si no sobró nada)")
        _, color, msg = evaluar(self.vale.Monto, ticket, gastado, cambio)
        self.lbl_resultado.setText(msg)
        self.lbl_resultado.setStyleSheet(
            f"background:{color.name()}; color:black; border-radius:8px; padding:12px;")

    def refrescar(self):
        v = db.obtener_vale(self.id_vale)
        if not v:
            QMessageBox.critical(self, "Error", "No se pudo leer el vale.")
            self.reject()
            return
        self.vale = v
        ticket_txt = "En espera" if v.Ticket is None else ("Sí" if v.Ticket else "No")
        gastado_txt = "En espera" if v.Gastado is None else money(v.Gastado)
        cambio_txt = "En espera" if v.Cambio is None else money(v.Cambio)
        self.lbl_info.setText(
            f"<b>{v.Mecanico}</b> — {v.FechaHoraEntrega:%d/%m/%Y %H:%M}<br>"
            f"Para: {v.Concepto}" + (f" ({v.Referencia})" if v.Referencia else "") + "<br>"
            f"Entregado: <b>{money(v.Monto)}</b> &nbsp; Ticket: {ticket_txt} &nbsp; "
            f"Gastó: {gastado_txt} &nbsp; Cambio: {cambio_txt}"
        )

        for w in (self.cmb_ticket, self.txt_gastado, self.txt_cambio):
            w.blockSignals(True)
        i = self.cmb_ticket.findData(None if v.Ticket is None else int(bool(v.Ticket)))
        self.cmb_ticket.setCurrentIndex(max(i, 0))
        self.txt_gastado.setText("" if v.Gastado is None else f"{float(v.Gastado):.2f}")
        self.txt_cambio.setText("" if v.Cambio is None else f"{float(v.Cambio):.2f}")
        for w in (self.cmb_ticket, self.txt_gastado, self.txt_cambio):
            w.blockSignals(False)

        cancelado = bool(v.Cancelado)
        sin_datos = v.Ticket is None and v.Gastado is None and v.Cambio is None
        self.form_widget.setVisible(not cancelado)
        self.btn_guardar.setVisible(not cancelado)
        self.btn_cancelar_vale.setVisible((not cancelado) and sin_datos)
        if cancelado:
            self.lbl_resultado.setText(f"Vale cancelado: {v.MotivoCancelacion or ''}")
            self.lbl_resultado.setStyleSheet(
                f"background:{COLOR_CANCELADO.name()}; color:black; border-radius:8px; padding:12px;")
        else:
            self.actualizar_resultado()

    def guardar(self):
        try:
            ticket, gastado, cambio = self.leer_valores()
        except ValueError:
            QMessageBox.warning(self, "Monto inválido", "Escribe solo números, sin negativos.")
            return
        ok, res = db.registrar_comprobacion(self.id_vale, ticket, gastado, cambio, self.id_usuario)
        if not ok:
            QMessageBox.critical(self, "No se pudo guardar", str(res))
            return
        self.accept()

    def cancelar_vale(self):
        motivo, ok = QInputDialog.getText(self, "Cancelar vale", "Motivo de la cancelación:")
        if not ok:
            return
        ok, res = db.cancelar_vale(self.id_vale, motivo, self.id_usuario)
        if ok:
            self.accept()
        else:
            QMessageBox.warning(self, "Cancelar vale", str(res))


# ─────────────────────────────────────────────────────────────
#  Ventana principal
# ─────────────────────────────────────────────────────────────
COLS = ["Folio", "Hora", "Mecánico", "Entregado", "Ticket", "Gastó", "Cambio",
        "Falta", "Estado", "Para qué"]
PESOS = [0.6, 0.8, 1.7, 1.2, 0.9, 1.2, 1.2, 1.2, 1.3, 2.2]
COLS_CENTRO = (0, 1, 3, 4, 5, 6, 7, 8)


class MainWindow(QWidget):
    def __init__(self, id_usuario):
        super().__init__()
        self.id_usuario = id_usuario
        self.setWindowTitle(f"Control de Dinero a Mecánicos {VERSION}")
        self.resize(1350, 760)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(12)

        top = QHBoxLayout()
        top.setSpacing(10)
        btn_nueva = QPushButton("＋ Nueva entrega")
        btn_nueva.setMinimumHeight(36)
        btn_nueva.clicked.connect(self.nueva_entrega)
        top.addWidget(btn_nueva)

        top.addSpacing(20)
        self.cmb_modo = QComboBox()
        self.cmb_modo.setMinimumHeight(36)
        self.cmb_modo.addItem("Entregas del día", "dia")
        self.cmb_modo.addItem("Pendientes de comprobar (todos los días)", "pend")
        self.cmb_modo.currentIndexChanged.connect(self.refrescar)
        top.addWidget(self.cmb_modo)

        self.date = QDateEdit(QDate.currentDate())
        self.date.setMinimumHeight(36)
        self.date.setCalendarPopup(True)
        self.date.setDisplayFormat("dd/MM/yyyy")
        self.date.dateChanged.connect(self.refrescar)
        top.addWidget(self.date)

        btn_hoy = QPushButton("Hoy")
        btn_hoy.setMinimumHeight(36)
        btn_hoy.clicked.connect(lambda: self.date.setDate(QDate.currentDate()))
        top.addWidget(btn_hoy)

        btn_ref = QPushButton("Actualizar")
        btn_ref.setMinimumHeight(36)
        btn_ref.clicked.connect(self.refrescar)
        top.addWidget(btn_ref)
        top.addStretch()
        lay.addLayout(top)

        self.tbl = TablaProporcional(COLS, PESOS)
        self.tbl.cellDoubleClicked.connect(self.abrir_vale)
        lay.addWidget(self.tbl, 1)

        hint = QLabel("Doble clic en un vale para capturar ticket, gasto y cambio.   "
                      "Verde = todo bien · Amarillo = en espera · Rojo = no cuadra.")
        hint.setStyleSheet("color: gray;")
        lay.addWidget(hint)

        self.lbl_totales = QLabel()
        f = QFont()
        f.setPointSize(12)
        f.setBold(True)
        self.lbl_totales.setFont(f)
        lay.addWidget(self.lbl_totales)

        self.vales = []
        self.refrescar()

    def refrescar(self):
        modo = self.cmb_modo.currentData()
        self.date.setEnabled(modo == "dia")
        if modo == "dia":
            d = self.date.date().toPyDate()
            self.vales = db.listar_vales(fecha_desde=d, fecha_hasta=d)
            fmt_hora = "%H:%M"
        else:
            self.vales = db.vales_pendientes()
            fmt_hora = "%d/%m %H:%M"

        self.tbl.setRowCount(len(self.vales))
        tot = dict(ent=0.0, gas=0.0, cam=0.0, fal=0.0)

        for r, v in enumerate(self.vales):
            if v.Estado == "CANCELADO":
                color = COLOR_CANCELADO
            elif v.Estado == "CORRECTO":
                color = COLOR_CORRECTO
            elif v.Estado in ("FALTA", "SOBRA"):
                color = COLOR_FALTA
            else:
                color = COLOR_ESPERA

            ticket_txt = "—" if v.Ticket is None else ("Sí" if v.Ticket else "No")
            vals = [
                str(v.IdVale), v.FechaHoraEntrega.strftime(fmt_hora), v.Mecanico,
                money(v.Monto), ticket_txt,
                "—" if v.Gastado is None else money(v.Gastado),
                "—" if v.Cambio is None else money(v.Cambio),
                money(v.Pendiente), v.Estado, v.Concepto,
            ]
            for c, val in enumerate(vals):
                it = QTableWidgetItem(val)
                it.setForeground(QColor("black"))
                it.setBackground(color)
                if c in COLS_CENTRO:
                    it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                else:
                    it.setTextAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
                self.tbl.setItem(r, c, it)

            if v.Estado != "CANCELADO":
                tot["ent"] += float(v.Monto)
                tot["gas"] += float(v.Gastado or 0)
                tot["cam"] += float(v.Cambio or 0)
                tot["fal"] += max(float(v.Pendiente), 0.0)

        self.tbl.ajustar()
        self.lbl_totales.setText(
            f"Entregado: {money(tot['ent'])}   |   Gastado: {money(tot['gas'])}   |   "
            f"Cambio devuelto: {money(tot['cam'])}   |   Falta por comprobar: {money(tot['fal'])}"
        )

    def nueva_entrega(self):
        dlg = NuevaEntregaDialog(self.id_usuario, self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.cmb_modo.setCurrentIndex(0)
            self.date.setDate(QDate.currentDate())
            self.refrescar()

    def abrir_vale(self, row, _col):
        if 0 <= row < len(self.vales):
            ComprobarDialog(self.vales[row].IdVale, self.id_usuario, self).exec()
            self.refrescar()


def main():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(levelname)s - %(message)s",
        handlers=[logging.StreamHandler(), logging.FileHandler("caja_vales.log", encoding="utf-8")],
    )
    app = QApplication(sys.argv)

    ok, msg = db.crear_tablas()
    if not ok:
        QMessageBox.critical(None, "Base de datos", msg)
        sys.exit(1)

    ok, id_usuario = db.asegurar_usuario_cajera()
    if not ok:
        QMessageBox.critical(None, "Base de datos", str(id_usuario))
        sys.exit(1)

    win = MainWindow(id_usuario)
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()