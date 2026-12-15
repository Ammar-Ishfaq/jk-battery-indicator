"""Window for choosing which battery to show."""
from gi.repository import GLib, Gtk


class Picker(Gtk.Window):
    def __init__(self, candidates, done):
        """candidates() -> [(address, name)]; done(address or None) is called once."""
        super().__init__(title="Choose your JK battery", default_width=420,
                         default_height=280, border_width=12)
        self.candidates, self.done = candidates, done
        self.shown = None
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.add(box)
        self.status = Gtk.Label(label="Looking for batteries", xalign=0, wrap=True)
        box.pack_start(self.status, False, False, 0)
        self.rows = Gtk.ListBox()
        self.rows.connect("row-selected", lambda _, row: self.use.set_sensitive(bool(row)))
        self.rows.connect("row-activated", lambda *_: self.finish())
        scroll = Gtk.ScrolledWindow(shadow_type=Gtk.ShadowType.IN)
        scroll.add(self.rows)
        box.pack_start(scroll, True, True, 0)
        hint = Gtk.Label(xalign=0, wrap=True, label="Not listed? Close the JK phone app, "
                         "and keep the battery on and near this computer.")
        box.pack_start(hint, False, False, 0)
        self.use = Gtk.Button(label="Use this battery", sensitive=False)
        self.use.connect("clicked", lambda *_: self.finish())
        box.pack_start(self.use, False, False, 0)
        self.rows.set_activate_on_single_click(False)
        self.connect("destroy", self._closed)
        self.timer = GLib.timeout_add(1000, self.refresh)
        self.show_all()

    def set_status(self, text):
        self.status.set_text(text)

    def refresh(self):
        found = self.candidates()
        if found != self.shown:
            self.shown = found
            row = self.rows.get_selected_row()
            selected = row.address if row else None
            for child in self.rows.get_children():
                self.rows.remove(child)
            for address, name in found:
                row = Gtk.ListBoxRow()
                row.address = address
                row.add(Gtk.Label(label=f"{name or 'Unnamed'}   ({address})",
                                  xalign=0, margin=8))
                self.rows.add(row)
                if address == selected:
                    self.rows.select_row(row)
            self.rows.show_all()
        return True

    def finish(self):
        row = self.rows.get_selected_row()
        if row:
            done, self.done = self.done, None
            self.destroy()
            done(row.address)

    def _closed(self, *_):
        GLib.source_remove(self.timer)
        if self.done:
            self.done(None)
