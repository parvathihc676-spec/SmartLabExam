/* SmartLabExam ESP32 RFID + OLED + Button - dynamic active exam
 * MFRC522: SS=5, SCK=18, MOSI=23, MISO=19, RST=4 (3.3V)
 * SSD1306: SDA=21, SCL=22 (3.3V)
 * Button: GPIO27 to GND, INPUT_PULLUP
 * Faculty starts an exam on the website; ESP32 fetches its ID automatically.
 */
#include <WiFi.h>
#include <HTTPClient.h>
#include <ArduinoJson.h>
#include <SPI.h>
#include <MFRC522.h>
#include <Wire.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>

// ---- Wi-Fi/server settings ----
const char* WIFI_SSID = "YOUR_2_4_GHZ_WIFI_NAME";
const char* WIFI_PASSWORD = "YOUR_WIFI_PASSWORD";
const char* SERVER_BASE = "https://smartlabexam-singapore.onrender.com"; // deployed Render service
// Exam ID is fetched dynamically; do not hardcode it.
int examId = -1;
String activeExamName = "No active exam";

#define RFID_SS_PIN 5
#define RFID_RST_PIN 4
#define RFID_SCK_PIN 18
#define RFID_MOSI_PIN 23
#define RFID_MISO_PIN 19
#define BUTTON_PIN 27
#define OLED_SDA_PIN 21
#define OLED_SCL_PIN 22
#define SCREEN_WIDTH 128
#define SCREEN_HEIGHT 64
#define OLED_RESET -1
#define OLED_ADDRESS 0x3C

MFRC522 rfid(RFID_SS_PIN, RFID_RST_PIN);
Adafruit_SSD1306 display(SCREEN_WIDTH, SCREEN_HEIGHT, &Wire, OLED_RESET);
String currentUID="", currentUSN="", currentStudentName="";
bool studentReady=false, allocationInProgress=false, activeExamScreenShown=false;
unsigned long popupUntil=0; bool showingAllocationPopup=false;
unsigned long lastButtonChange=0, lastWifiRetry=0, lastExamCheck=0;
int lastButtonState=HIGH;
const unsigned long debounceMs=45, examCheckInterval=5000;


void showMessage(const String& a,const String& b="",const String& c="",const String& d="") {
 display.clearDisplay(); display.setTextColor(SSD1306_WHITE); display.setTextSize(1); display.setCursor(0,0);
 display.println(a); if(b.length())display.println(b); if(c.length())display.println(c); if(d.length())display.println(d); display.display();
}
void showProgramPopup(const String& usn,int program,const String& question="") {
 display.clearDisplay(); display.setTextColor(SSD1306_WHITE); display.setTextSize(1); display.setCursor(0,0); display.println("PROGRAM ALLOCATED");
 display.setTextSize(3); display.setCursor(0,18); display.print("P"); display.print(program);
 display.setTextSize(1); display.setCursor(0,50); display.println(usn);
 display.display(); showingAllocationPopup=true; activeExamScreenShown=false; popupUntil=millis()+15000;
 Serial.printf("Allocated %s -> P%d | %s\n",usn.c_str(),program,question.c_str());
}
String uidToString(){ String uid=""; for(byte i=0;i<rfid.uid.size;i++){if(rfid.uid.uidByte[i]<0x10)uid+="0";uid+=String(rfid.uid.uidByte[i],HEX);} uid.toUpperCase();return uid; }
bool ensureWiFi(){
 if(WiFi.status()==WL_CONNECTED)return true; if(millis()-lastWifiRetry<5000)return false; lastWifiRetry=millis();
 showMessage("Wi-Fi disconnected","Reconnecting..."); WiFi.disconnect(); WiFi.begin(WIFI_SSID,WIFI_PASSWORD); unsigned long t=millis();
 while(WiFi.status()!=WL_CONNECTED&&millis()-t<12000)delay(250);
 if(WiFi.status()==WL_CONNECTED){showMessage("Wi-Fi connected",WiFi.localIP().toString());return true;}
 showMessage("Wi-Fi unavailable","Check hotspot/router");return false;
}
bool postJson(const String& endpoint,const String& payload,String& response,int& code){
 if(!ensureWiFi())return false; HTTPClient http; http.begin(String(SERVER_BASE)+endpoint); http.setTimeout(8000); http.addHeader("Content-Type","application/json"); code=http.POST(payload); response=(code>0)?http.getString():""; http.end(); return code>0;
}
bool getRequest(const String& endpoint,String& response,int& code){
 if(!ensureWiFi())return false; HTTPClient http; http.begin(String(SERVER_BASE)+endpoint); http.setTimeout(8000); code=http.GET(); response=(code>0)?http.getString():""; http.end(); return code>0;
}
void fetchActiveExam(){
 String response; int code=0; if(!getRequest("/api/hardware/active-exam",response,code)||code!=200)return;
 StaticJsonDocument<512> doc; if(deserializeJson(doc,response))return;
 if(!(doc["active"]|false)){
  bool wasActive=(examId>0); examId=-1; activeExamName="No active exam";
  studentReady=false;currentUSN="";currentStudentName="";currentUID="";activeExamScreenShown=false;
  if(wasActive || (!showingAllocationPopup && !activeExamScreenShown)){showMessage("SmartLabExam","No active exam","Faculty: start exam");activeExamScreenShown=true;}
  return;
 }
 int id=doc["exam_id"]|-1; String name=doc["exam_name"]|"Active Examination"; if(id<=0)return;
 bool changed=(id!=examId); examId=id; activeExamName=name;
 Serial.printf("Active exam ID: %d | %s\n",examId,activeExamName.c_str());
 if(changed){studentReady=false;currentUSN="";currentStudentName="";currentUID="";activeExamScreenShown=false;}
 // Do not redraw the idle exam screen while an RFID identification or 15-second allocation popup is visible.
 if((changed || !activeExamScreenShown) && !showingAllocationPopup && !studentReady){showMessage("ACTIVE EXAM",activeExamName,"Exam ID: "+String(examId),"Tap RFID card");activeExamScreenShown=true;}
}
void scanCard(){
 if(!rfid.PICC_IsNewCardPresent()||!rfid.PICC_ReadCardSerial())return;
 String scannedUID=uidToString(); rfid.PICC_HaltA(); rfid.PCD_StopCrypto1(); if(studentReady&&scannedUID==currentUID)return;
 currentUID=scannedUID; Serial.print("Scanned RFID UID: ");Serial.println(currentUID);
 currentUSN="";currentStudentName="";studentReady=false;showMessage("RFID detected","UID: "+currentUID,"Looking up student...");
 StaticJsonDocument<160> req;req["uid"]=currentUID;String payload;serializeJson(req,payload);String response;int code=0;
 if(!postJson("/api/hardware/identify",payload,response,code)){showMessage("Server connection","failed","Check server IP/Wi-Fi");return;}
 StaticJsonDocument<512> doc;DeserializationError err=deserializeJson(doc,response);
 if(code!=200||err||!(doc["success"]|false)){String msg=doc["error"]|"Student not linked";showMessage("RFID not linked",msg,"Ask admin to link UID");return;}
 currentUSN=doc["usn"].as<String>();currentStudentName=doc["name"].as<String>();studentReady=true;
 showMessage("Student identified",currentUSN,currentStudentName,"Press physical button");
}
void allocateProgram(){
 if(allocationInProgress)return;
 if(examId<=0){showMessage("No active exam","Faculty must start exam");return;}
 allocationInProgress=true; String targetUSN=studentReady?currentUSN:"NEXT IN CURSOR"; showMessage("Allocating...",targetUSN,"Please wait");
 StaticJsonDocument<192> req; req["exam_id"]=examId; if(studentReady)req["usn"]=currentUSN; String payload;serializeJson(req,payload);String response;int code=0;
 bool ok=postJson("/api/hardware/allocate",payload,response,code);StaticJsonDocument<768> doc;DeserializationError err=deserializeJson(doc,response);
 if(!ok||code!=200||err||!(doc["success"]|false)){String msg=doc["error"]|"Allocation failed";showMessage("Allocation failed",targetUSN,msg,"Retry after checking");allocationInProgress=false;return;}
 int program=doc["program"]|0; String usn=doc["usn"].as<String>(); String question=doc["question"].as<String>(); showProgramPopup(usn,program,question);
 studentReady=false;currentUSN="";currentStudentName="";currentUID="";allocationInProgress=false;
}
void handleButton(){int reading=digitalRead(BUTTON_PIN);if(reading!=lastButtonState){lastButtonChange=millis();lastButtonState=reading;}
 if(reading==LOW&&millis()-lastButtonChange>debounceMs){while(digitalRead(BUTTON_PIN)==LOW)delay(5);lastButtonChange=millis();allocateProgram();}}
void setup(){
 Serial.begin(115200);pinMode(BUTTON_PIN,INPUT_PULLUP);Wire.begin(OLED_SDA_PIN,OLED_SCL_PIN);
 if(!display.begin(SSD1306_SWITCHCAPVCC,OLED_ADDRESS)){Serial.println("OLED initialization failed");while(true)delay(1000);}
 showMessage("SmartLabExam","Starting device...");SPI.begin(RFID_SCK_PIN,RFID_MISO_PIN,RFID_MOSI_PIN,RFID_SS_PIN);rfid.PCD_Init();WiFi.mode(WIFI_STA);WiFi.begin(WIFI_SSID,WIFI_PASSWORD);
 showMessage("Connecting Wi-Fi",WIFI_SSID);unsigned long t=millis();while(WiFi.status()!=WL_CONNECTED&&millis()-t<15000)delay(300);
 if(WiFi.status()==WL_CONNECTED){Serial.print("ESP32 IP: ");Serial.println(WiFi.localIP());Serial.print("Server: ");Serial.println(SERVER_BASE);fetchActiveExam();lastExamCheck=millis();}
 else showMessage("Wi-Fi not connected","Check credentials","Will retry");lastButtonState=digitalRead(BUTTON_PIN);
}
void loop(){ensureWiFi();if(millis()-lastExamCheck>=examCheckInterval){lastExamCheck=millis();fetchActiveExam();}scanCard();handleButton();if(showingAllocationPopup && millis()>popupUntil){showingAllocationPopup=false;showMessage(examId>0?"ACTIVE EXAM":"SmartLabExam",examId>0?activeExamName:"No active exam",examId>0?"Tap RFID or press button":"Faculty: start exam","Button = next USN");activeExamScreenShown=true;}delay(15);}
