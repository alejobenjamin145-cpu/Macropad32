#include <Arduino.h>
#define PIN_BAT_ADC 12
void setup() {
    pinMode(PIN_BAT_ADC, INPUT);
    analogSetPinAttenuation(PIN_BAT_ADC, ADC_11db);
    uint32_t mv = analogReadMilliVolts(PIN_BAT_ADC);
}
void loop() {}
