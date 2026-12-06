// Batsy camera mount on an Arduino Uno with a PCA9685 servo driver (the servos' own power on its screw terminal).
// Same one-line commands over USB as camera_mount_uno (115200 baud, each answered with the status JSON):
//   ?  status · T <deg> tilt · R <deg> turn · S <speed> spin · X stop · C center · Z zero · K <dps> <stop µs> <dir>
//
//   Uno 5V -> PCA9685 VCC, GND -> GND, A4 -> SDA, A5 -> SCL. Servo power (5-6 V) -> the PCA9685's screw V+ / GND.
//   pan  = MG995, 360° continuous, on channel 0: a timed spin at a calibrated degrees-per-second.
//   tilt = MG90S, 180°, on channel 1: a real angle.
#include <Wire.h>
#include <Adafruit_PWMServoDriver.h>
#include <EEPROM.h>

const int PAN_CH = 0, TILT_CH = 1;
const int TILT_MIN = 10, TILT_MAX = 170;

struct Cal { uint32_t magic; float dps; int stopUs; int dir; int tilt; };
Cal cal = {0xBA75CA12, 290.0, 1500, 1, 90};  // 290°/s at full speed: measured on this MG995

Adafruit_PWMServoDriver pca = Adafruit_PWMServoDriver(0x40);
bool panOn = false;
float panEst = 0;
int tiltNow = 90, speedNow = 0;
unsigned long spinFrom = 0, turnUntil = 0;
String buf;

void saveCal() { EEPROM.put(0, cal); }

void panPulse(int speed) {
  if (speed == 0) { pca.setPWM(PAN_CH, 0, 4096); panOn = false; return; }  // fully off: no pulses, no creeping
  pca.writeMicroseconds(PAN_CH, cal.stopUs + cal.dir * speed * 5);         // ±500 µs at full speed
  panOn = true;
}

void account() {
  if (speedNow != 0) {
    unsigned long now = millis();
    panEst += cal.dps * (speedNow / 100.0) * (now - spinFrom) / 1000.0;
    spinFrom = now;
  }
}

// Its own power on the PCA9685: full speed. A short ramp up still (easier on the gears), one servo at a time.
const int MAX_SPEED = 100;

void startSpin(int speed, unsigned long ms) {
  account();
  int target = constrain(speed, -MAX_SPEED, MAX_SPEED);
  for (int k = 1; k <= 8; k++) {  // the ramp counts toward the turn (as half its time at full speed)
    panPulse(target * k / 8);
    delay(50);
  }
  speedNow = target;
  spinFrom = millis() - 200;
  turnUntil = ms ? millis() + (ms > 200 ? ms - 200 : 0) : 0;
  panPulse(speedNow);
}

void stopPan() { account(); speedNow = 0; turnUntil = 0; panPulse(0); }

void tiltWrite(int deg) {  // MG90S: 500 µs = 0°, 2400 µs = 180°
  pca.writeMicroseconds(TILT_CH, 500 + (long)deg * 1900 / 180);
}

void tiltTo(int deg) {  // gently, so the camera doesn't jerk
  if (speedNow) stopPan();  // one servo at a time (the board's USB power can't feed both at once)
  deg = constrain(deg, TILT_MIN, TILT_MAX);
  int step = deg > tiltNow ? 1 : -1;
  while (tiltNow != deg) {
    tiltNow += step;
    tiltWrite(tiltNow);
    delay(8);
    if (turnUntil && millis() >= turnUntil) stopPan();
  }
  cal.tilt = tiltNow;
  saveCal();
}

void turnBy(float deg) {  // slower for small turns: less overshoot
  if (fabs(deg) < 1) return;
  int speed = fabs(deg) < 30 ? 35 : MAX_SPEED;
  unsigned long ms = (unsigned long)(fabs(deg) / (cal.dps * speed / 100.0) * 1000.0);
  startSpin(deg > 0 ? speed : -speed, ms);
}

void status() {
  account();
  Serial.print(F("{\"name\":\"batsy-cam\",\"pan\":")); Serial.print(panEst, 1);
  Serial.print(F(",\"tilt\":")); Serial.print(tiltNow);
  Serial.print(F(",\"moving\":")); Serial.print(speedNow ? F("true") : F("false"));
  Serial.print(F(",\"speed\":")); Serial.print(speedNow);
  Serial.print(F(",\"dps\":")); Serial.print(cal.dps, 1);
  Serial.print(F(",\"stop\":")); Serial.print(cal.stopUs);
  Serial.print(F(",\"dir\":")); Serial.print(cal.dir);
  Serial.println(F("}"));
}

void run(String c) {
  c.trim();
  if (!c.length()) return;
  char op = toupper(c[0]);
  String rest = c.substring(1);
  rest.trim();
  switch (op) {
    case 'T': tiltTo(rest.toInt()); break;
    case 'R': turnBy(constrain(rest.toFloat(), -720, 720)); break;
    case 'S': startSpin(rest.toInt(), 0); break;
    case 'X': stopPan(); break;
    case 'Z': stopPan(); panEst = 0; break;
    case 'C': {
      stopPan();
      float back = fmod(panEst, 360.0);  // the short way round
      if (back > 180) back -= 360;
      if (back < -180) back += 360;
      turnBy(-back);
      tiltTo(90);
      break;
    }
    case 'K': {
      float dps = rest.toFloat();
      int sp = rest.indexOf(' ');
      int stopUs = sp > 0 ? rest.substring(sp + 1).toInt() : cal.stopUs;
      int sp2 = sp > 0 ? rest.indexOf(' ', sp + 1) : -1;
      int dir = sp2 > 0 ? rest.substring(sp2 + 1).toInt() : cal.dir;
      if (dps > 5 && dps < 2000) cal.dps = dps;
      if (stopUs >= 1300 && stopUs <= 1700) cal.stopUs = stopUs;
      cal.dir = dir < 0 ? -1 : 1;
      saveCal();
      break;
    }
  }
  status();
}

void setup() {
  Serial.begin(115200);
  pca.begin();
  pca.setOscillatorFrequency(27000000);
  pca.setPWMFreq(50);
  delay(10);
  pca.setPWM(PAN_CH, 0, 4096);  // pan still
  Cal c;
  EEPROM.get(0, c);
  if (c.magic == cal.magic && c.dps > 5 && c.dps < 2000) cal = c;
  tiltNow = constrain(cal.tilt, TILT_MIN, TILT_MAX);
  tiltWrite(tiltNow);
  status();
}

void loop() {
  while (Serial.available()) {
    char ch = Serial.read();
    if (ch == '\n') { run(buf); buf = ""; }
    else if (ch != '\r' && buf.length() < 40) buf += ch;
  }
  if (turnUntil && millis() >= turnUntil) stopPan();
}
