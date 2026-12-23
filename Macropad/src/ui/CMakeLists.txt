SET(SOURCES ui_comp_button5.c
    ui_comp.c
    ui_ScreenMain.c
    ui_ScreenWidgets.c
    ui_ScreenMedia.c
    ui_ScreenWeb.c
    ui.c
    ui_comp_hook.c
    ui_helpers.c
    ui_events.c)

add_library(ui ${SOURCES})
