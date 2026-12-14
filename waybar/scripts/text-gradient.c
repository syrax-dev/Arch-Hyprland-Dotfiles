/* Render Waybar labels and selected glyphs with the shared accent gradient. */
#include <gtk/gtk.h>
#include <pango/pangocairo.h>

static void draw_coffee(cairo_t *cr, double center_x, double center_y)
{
    cairo_translate(cr, center_x - 12, center_y - 12);
    cairo_set_line_width(cr, 1.8);
    cairo_set_line_cap(cr, CAIRO_LINE_CAP_ROUND);
    cairo_set_line_join(cr, CAIRO_LINE_JOIN_ROUND);

    /* Cup, handle, and saucer. */
    cairo_move_to(cr, 4, 9);
    cairo_line_to(cr, 17, 9);
    cairo_line_to(cr, 17, 13);
    cairo_curve_to(cr, 17, 20, 4, 20, 4, 13);
    cairo_close_path(cr);
    cairo_move_to(cr, 17, 10);
    cairo_curve_to(cr, 24, 9, 23, 16, 17, 15);
    cairo_move_to(cr, 3, 22);
    cairo_line_to(cr, 19, 22);

    /* Steam. */
    cairo_move_to(cr, 8, 6);
    cairo_curve_to(cr, 6, 4, 10, 3, 8, 1);
    cairo_move_to(cr, 13, 6);
    cairo_curve_to(cr, 11, 4, 15, 3, 13, 1);
    cairo_stroke(cr);
}

static gboolean draw_gradient(GtkWidget *widget, cairo_t *cr, gpointer unused)
{
    (void) unused;
    GtkStyleContext *style = gtk_widget_get_style_context(widget);
    GdkRGBA accent, lavender, foreground;
    gtk_style_context_get_color(style, gtk_style_context_get_state(style), &foreground);
    if (foreground.alpha < 0.05)
        return FALSE;
    if (!gtk_style_context_lookup_color(style, "mauve", &accent) ||
        !gtk_style_context_lookup_color(style, "lavender", &lavender))
        return FALSE;

    GtkAllocation allocation;
    PangoRectangle ink, logical;
    int x, y;
    PangoLayout *layout = gtk_label_get_layout(GTK_LABEL(widget));
    gboolean coffee = g_str_equal(gtk_widget_get_name(widget), "idle_inhibitor") &&
                      gtk_style_context_has_class(style, "activated");
    pango_layout_get_pixel_extents(layout, &ink, &logical);
    if (!coffee && ink.width < 1)
        return FALSE;

    gtk_widget_get_allocation(widget, &allocation);
    gtk_label_get_layout_offsets(GTK_LABEL(widget), &x, &y);
    x -= allocation.x;
    y -= allocation.y;
    /* Let GTK paint the CSS box so the pill keeps its margins and corners. */
    GTK_WIDGET_GET_CLASS(widget)->draw(widget, cr);

    double center_x = x + logical.x + logical.width / 2.0;
    double center_y = y + logical.y + logical.height / 2.0;
    double left = coffee ? center_x - 10 : x + ink.x;
    double width = coffee ? 20 : ink.width;
    cairo_pattern_t *gradient = cairo_pattern_create_linear(left, 0, left + width, 0);
    cairo_pattern_add_color_stop_rgba(gradient, 0, accent.red, accent.green, accent.blue, accent.alpha * foreground.alpha);
    cairo_pattern_add_color_stop_rgba(gradient, 1, lavender.red, lavender.green, lavender.blue, lavender.alpha * foreground.alpha);
    cairo_set_source(cr, gradient);
    if (coffee) {
        cairo_save(cr);
        draw_coffee(cr, center_x, center_y);
        cairo_restore(cr);
    } else {
        cairo_move_to(cr, x, y);
        pango_cairo_layout_path(cr, layout);
        cairo_fill(cr);
    }
    cairo_pattern_destroy(gradient);
    return TRUE;
}

static gboolean connect_label(GSignalInvocationHint *hint, guint count,
                              const GValue *values, gpointer unused)
{
    (void) hint;
    (void) count;
    (void) unused;
    GtkWidget *widget = g_value_get_object(&values[0]);
    if (GTK_IS_LABEL(widget)) {
        const char *name = gtk_widget_get_name(widget);
        gboolean match = g_str_equal(name, "idle_inhibitor") ||
                         g_str_equal(name, "custom-power");
        if (match && !g_object_get_data(G_OBJECT(widget), "waybar-text-gradient")) {
            g_object_set_data(G_OBJECT(widget), "waybar-text-gradient", GINT_TO_POINTER(1));
            g_signal_connect(widget, "draw", G_CALLBACK(draw_gradient), NULL);
        }
    }
    return TRUE;
}

G_MODULE_EXPORT void gtk_module_init(gint *argc, gchar ***argv)
{
    (void) argc;
    (void) argv;
    gpointer widget_class = g_type_class_ref(GTK_TYPE_WIDGET);
    g_signal_add_emission_hook(g_signal_lookup("map", GTK_TYPE_WIDGET), 0, connect_label, NULL, NULL);
    g_type_class_unref(widget_class);
}
