#include <gtk/gtk.h>
#include <gmodule.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define MAX_PALETTE_COLORS 32
#define ANIM_DURATION_US 420000

typedef struct {
    gchar name[32];
    guchar r;
    guchar g;
    guchar b;
} PaletteColor;

typedef struct {
    PaletteColor colors[MAX_PALETTE_COLORS];
    gsize count;
} PaletteSet;

typedef struct {
    GtkCssProvider *provider;
    gchar *css_path;
    gchar *palette_path;
    gchar *template_body;
    PaletteSet start;
    PaletteSet current;
    PaletteSet target;
    gboolean has_colors;
    gint64 anim_start_us;
    guint timer_id;
} IslandGtkState;

static gboolean parse_hex_rgb(const gchar *token, guchar *r, guchar *g, guchar *b)
{
    if (!token || token[0] != '#')
        return FALSE;
    size_t len = strlen(token);
    if (len < 7)
        return FALSE;
    for (int i = 1; i <= 6; i++) {
        if (!g_ascii_isxdigit(token[i]))
            return FALSE;
    }
    guint rv = 0, gv = 0, bv = 0;
    if (sscanf(token + 1, "%02x%02x%02x", &rv, &gv, &bv) != 3)
        return FALSE;
    *r = (guchar)rv;
    *g = (guchar)gv;
    *b = (guchar)bv;
    return TRUE;
}

static gboolean load_palette_file(const gchar *path, PaletteSet *out)
{
    g_autofree gchar *contents = NULL;
    if (!g_file_get_contents(path, &contents, NULL, NULL))
        return FALSE;

    out->count = 0;
    g_auto(GStrv) lines = g_strsplit(contents, "\n", -1);
    for (int i = 0; lines[i] != NULL && out->count < MAX_PALETTE_COLORS; i++) {
        const gchar *line = g_strstrip(lines[i]);
        if (!g_str_has_prefix(line, "@define-color "))
            continue;
        gchar name_buf[32] = {0};
        gchar hex_buf[32] = {0};
        if (sscanf(line, "@define-color %31s %31[^; \t\r\n];", name_buf, hex_buf) == 2) {
            guchar r = 0, g = 0, b = 0;
            if (parse_hex_rgb(hex_buf, &r, &g, &b)) {
                PaletteColor *slot = &out->colors[out->count++];
                g_strlcpy(slot->name, name_buf, sizeof(slot->name));
                slot->r = r;
                slot->g = g;
                slot->b = b;
            }
        }
    }
    return out->count > 0;
}

static gboolean palette_equals(const PaletteSet *a, const PaletteSet *b)
{
    if (a->count != b->count)
        return FALSE;
    for (gsize i = 0; i < a->count; i++) {
        if (g_strcmp0(a->colors[i].name, b->colors[i].name) != 0 ||
            a->colors[i].r != b->colors[i].r ||
            a->colors[i].g != b->colors[i].g ||
            a->colors[i].b != b->colors[i].b)
            return FALSE;
    }
    return TRUE;
}

static const PaletteColor *find_color(const PaletteSet *set, const gchar *name)
{
    for (gsize i = 0; i < set->count; i++) {
        if (g_strcmp0(set->colors[i].name, name) == 0)
            return &set->colors[i];
    }
    return NULL;
}

static gchar *load_css_template(const gchar *css_path)
{
    g_autofree gchar *raw = NULL;
    if (!g_file_get_contents(css_path, &raw, NULL, NULL))
        return NULL;

    GString *body = g_string_new(NULL);
    g_auto(GStrv) lines = g_strsplit(raw, "\n", -1);
    for (int i = 0; lines[i] != NULL; i++) {
        if (g_strstr_len(lines[i], -1, "@import") != NULL &&
            g_strstr_len(lines[i], -1, "active.css") != NULL)
            continue;
        g_string_append(body, lines[i]);
        if (lines[i + 1] != NULL)
            g_string_append_c(body, '\n');
    }
    return g_string_free(body, FALSE);
}

static void load_final_css(IslandGtkState *state)
{
    g_autoptr(GError) error = NULL;
    if (!gtk_css_provider_load_from_path(state->provider, state->css_path, &error))
        g_warning("Could not load Island GTK palette (%s): %s", state->css_path, error->message);
}

static gboolean tick_palette_animation(gpointer user_data)
{
    IslandGtkState *state = (IslandGtkState *)user_data;
    gint64 elapsed = MAX(0, g_get_monotonic_time() - state->anim_start_us);
    double raw = (double)elapsed / (double)ANIM_DURATION_US;
    if (raw >= 1.0) {
        state->timer_id = 0;
        state->current = state->target;
        g_clear_pointer(&state->template_body, g_free);
        load_final_css(state);
        return G_SOURCE_REMOVE;
    }

    double eased = 1.0 - pow(1.0 - raw, 3.0);
    GString *css = g_string_sized_new(4096);
    state->current.count = state->target.count;
    for (gsize i = 0; i < state->target.count; i++) {
        const PaletteColor *dst = &state->target.colors[i];
        const PaletteColor *src = find_color(&state->start, dst->name);
        if (!src)
            src = dst;
        guchar r = (guchar)lround(src->r + (dst->r - src->r) * eased);
        guchar g = (guchar)lround(src->g + (dst->g - src->g) * eased);
        guchar b = (guchar)lround(src->b + (dst->b - src->b) * eased);
        state->current.colors[i] = *dst;
        state->current.colors[i].r = r;
        state->current.colors[i].g = g;
        state->current.colors[i].b = b;
        g_string_append_printf(css, "@define-color %s #%02x%02x%02x;\n", dst->name, r, g, b);
    }
    if (state->template_body)
        g_string_append(css, state->template_body);

    g_autoptr(GError) error = NULL;
    if (!gtk_css_provider_load_from_data(state->provider, css->str, (gssize)css->len, &error)) {
        state->timer_id = 0;
        g_string_free(css, TRUE);
        g_clear_pointer(&state->template_body, g_free);
        load_final_css(state);
        return G_SOURCE_REMOVE;
    }
    g_string_free(css, TRUE);
    return G_SOURCE_CONTINUE;
}

static void reload_palette(GFileMonitor *monitor, GFile *file, GFile *other_file,
                           GFileMonitorEvent event, gpointer data)
{
    (void)monitor;
    (void)file;
    (void)other_file;
    if (event == G_FILE_MONITOR_EVENT_DELETED)
        return;

    IslandGtkState *state = (IslandGtkState *)data;
    PaletteSet next = {0};
    if (!load_palette_file(state->palette_path, &next)) {
        load_final_css(state);
        return;
    }

    if (!state->has_colors) {
        state->target = next;
        state->current = next;
        state->has_colors = TRUE;
        load_final_css(state);
        return;
    }

    if (palette_equals(&state->target, &next))
        return;

    if (state->timer_id != 0) {
        g_source_remove(state->timer_id);
        state->timer_id = 0;
    }

    state->start = state->current;
    state->target = next;
    g_clear_pointer(&state->template_body, g_free);
    state->template_body = load_css_template(state->css_path);
    if (!state->template_body) {
        state->current = next;
        load_final_css(state);
        return;
    }

    state->anim_start_us = g_get_monotonic_time();
    state->timer_id = g_timeout_add(24, tick_palette_animation, state);
}

static const gchar *select_css_for_program(const gchar *program)
{
    if (!program)
        return NULL;
    if (g_strcmp0(program, "thunar") == 0 ||
        g_strcmp0(program, "xdg-desktop-portal-gtk") == 0)
        return "thunar-island.css";

    static const gchar *const browsers[] = {
        "zen", "Zen", "zen-bin",
        "firefox", "Firefox", "firefox-bin",
        "Tor Browser", "tor-browser",
        "google-chrome", "chrome",
        "brave", "brave-browser",
        "microsoft-edge", "msedge",
        NULL
    };
    for (int i = 0; browsers[i] != NULL; i++) {
        if (g_strcmp0(program, browsers[i]) == 0)
            return "browser-island.css";
    }
    return NULL;
}

G_MODULE_EXPORT void gtk_module_init(gint *argc, gchar ***argv)
{
    (void)argc;
    (void)argv;
}

G_MODULE_EXPORT void gtk_module_display_init(GdkDisplay *display)
{
    const gchar *css_file = select_css_for_program(g_get_prgname());
    if (!css_file)
        return;

    IslandGtkState *state = g_new0(IslandGtkState, 1);
    state->provider = gtk_css_provider_new();
    state->css_path = g_build_filename(g_get_user_config_dir(), "gtk-3.0", css_file, NULL);
    state->palette_path = g_build_filename(g_get_user_config_dir(), "waybar", "colors", "active.css", NULL);

    reload_palette(NULL, NULL, NULL, G_FILE_MONITOR_EVENT_CHANGED, state);
    gtk_style_context_add_provider_for_screen(
        gdk_display_get_default_screen(display),
        GTK_STYLE_PROVIDER(state->provider),
        GTK_STYLE_PROVIDER_PRIORITY_USER + 1
    );

    g_autoptr(GFile) palette = g_file_new_for_path(state->palette_path);
    GFileMonitor *monitor = g_file_monitor_file(palette, G_FILE_MONITOR_WATCH_MOVES, NULL, NULL);
    if (monitor)
        g_signal_connect(monitor, "changed", G_CALLBACK(reload_palette), state);
}
