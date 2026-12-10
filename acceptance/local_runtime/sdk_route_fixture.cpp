// Reuse the owned timing fixture's actual I/O and WinHTTP consumer.
#define wmain Ark50TimingFixtureMain
#include "frida_fixture.cpp"
#undef wmain
#include <climits>
#include <cstring>
#include <cstddef>
#include <memory>
#include <new>
#include <map>
#include <functional>
#include <thread>

// Owned stand-ins for the verified MSVC Qt this/sret call shapes. This fixture
// never loads client SDK/Qt DLLs; real SDK behavior remains a separate measure.
struct QtFixtureValue { std::shared_ptr<std::string> text; };
static HttpReceipt qtHttp{};
static bool qtConsumed=false;
static size_t qtTargetChars=0;
extern "C" __declspec(dllexport) __declspec(noinline)
void* Ark50QtCopy(void* out, const QtFixtureValue* value) {
    new(out) QtFixtureValue{value->text}; return out;
}
extern "C" __declspec(dllexport) __declspec(noinline)
void* Ark50QtUrl(const QtFixtureValue* value, void* out) { return Ark50QtCopy(out,value); }
extern "C" __declspec(dllexport) __declspec(noinline)
void* Ark50QtEncoded(const QtFixtureValue* value, void* out, int32_t) { return Ark50QtCopy(out,value); }
extern "C" __declspec(dllexport) __declspec(noinline)
const char* Ark50QtData(const QtFixtureValue* value) { return value->text->c_str(); }
extern "C" __declspec(dllexport) __declspec(noinline)
int32_t Ark50QtSize(const QtFixtureValue* value) { return int32_t(value->text->size()); }
extern "C" __declspec(dllexport) __declspec(noinline)
void Ark50QtDestroy(QtFixtureValue* value) { value->~QtFixtureValue(); }
extern "C" __declspec(dllexport) __declspec(noinline)
void* Ark50QtUtf8(void* out, const char* data, int32_t length) {
    new(out) QtFixtureValue{std::make_shared<std::string>(data,length < 0 ? std::strlen(data) : size_t(length))}; return out;
}
extern "C" __declspec(dllexport) __declspec(noinline)
void* Ark50QtFromString(void* out, const QtFixtureValue* value, int32_t) { return Ark50QtCopy(out,value); }
extern "C" __declspec(dllexport) __declspec(noinline)
void* Ark50QtEmpty(void* out) { new(out) QtFixtureValue{std::make_shared<std::string>()}; return out; }
extern "C" __declspec(dllexport) __declspec(noinline)
void Ark50QtSetUrl(QtFixtureValue* request, const QtFixtureValue* url) { request->text=url->text; }
extern "C" __declspec(dllexport) __declspec(noinline)
void* Ark50QtCreateRequest(void*, int32_t, const QtFixtureValue* request, void*) {
    qtTargetChars=request->text->size();
    const std::wstring url(request->text->begin(),request->text->end());
    qtConsumed=qtTargetChars && Ark50OwnedGet(url.data(),uint32_t(url.size()),&qtHttp);
    return nullptr;
}

struct FixtureMap { volatile LONG ref=1; DWORD magic=0x41524b35; std::map<std::string,std::string> values; };
static LONG mapAllocations=0; static bool invalidMapFree=false; static FixtureMap* retainedMap=nullptr;
static uint64_t sdkEventSource[4]{};
static bool authArguments=false;
static bool unknownAuthTarget=false;
static volatile LONG loginRequested=0;
static std::function<void()> queuedSdkWork;
extern "C" __declspec(dllexport) __declspec(noinline) void Ark50Dispatch(std::function<void()> work) { queuedSdkWork=std::move(work); }
extern "C" __declspec(dllexport) __declspec(noinline)
void* Ark50MapCreate() { InterlockedIncrement(&mapAllocations); return new FixtureMap; }
extern "C" __declspec(dllexport) __declspec(noinline)
void Ark50MapDestroy(FixtureMap* data) { if(data->magic!=0x41524b35 || data->ref!=0) { invalidMapFree=true; return; } delete data; InterlockedDecrement(&mapAllocations); }
extern "C" __declspec(dllexport) __declspec(noinline)
void* Ark50MapInsert(FixtureMap** map,void* out,const QtFixtureValue* key,const QtFixtureValue* value) {
    (*map)->values[*key->text]=*value->text; return out;
}
extern "C" __declspec(dllexport) __declspec(noinline)
void* Ark50BytesUtf8(void* out,const char* data,int length) { return Ark50QtUtf8(out,data,length); }
extern "C" __declspec(dllexport) __declspec(noinline)
bool Ark50Inherits(void* object,const char* name) { return object==sdkEventSource && (std::strcmp(name,"LoginWidget")==0 || std::strcmp(name,"NetWorkImpl")==0); }
extern "C" __declspec(dllexport) __declspec(noinline)
void Ark50ObjectDestroy(void*) { ++sdkEventSource[1]; }
extern "C" __declspec(dllexport) __declspec(noinline)
void Ark50EventGet(void*) { ++sdkEventSource[2]; }
struct GrantStringFixture { const wchar_t* value; };
struct GrantInfoFixture { unsigned char prefix[16]{};int application=0;unsigned char padding[20]{};GrantStringFixture code{L"fixture-private-grant-code"},uid{L"12345678"}; };
static_assert(offsetof(GrantInfoFixture,code)==0x28 && offsetof(GrantInfoFixture,uid)==0x30);
static GrantInfoFixture grantInfo;
extern "C" __declspec(dllexport) __declspec(noinline) int Ark50GrantStringSize(GrantStringFixture* p) { return int(std::wcslen(p->value)); }
extern "C" __declspec(dllexport) __declspec(noinline) const wchar_t* Ark50GrantStringUtf16(GrantStringFixture* p) { return p->value; }
extern "C" __declspec(dllexport) __declspec(noinline) void Ark50HgBasicResult(void*,int error,void*) { sdkEventSource[0]+=error+1; }
extern "C" __declspec(dllexport) __declspec(noinline) void Ark50HgGrantResult(void*,int error,void*) { sdkEventSource[0]+=error+2; }
extern "C" __declspec(dllexport) __declspec(noinline) void Ark50HgLoginStep(void*,int step,int result) { sdkEventSource[0]+=step+result; }
extern "C" __declspec(dllexport) __declspec(noinline)
void Ark50EventPost(void* source,int action,FixtureMap** cookies,FixtureMap** headers,QtFixtureValue* body,std::function<void()> callback) {
    if(action!=302) return;
    const std::string expected=R"({"phone":"00000000000","password":"fixture-synthetic-password"})";
    authArguments=source==sdkEventSource && (*cookies)->values.empty() && (*headers)->values["Content-Type"]=="application/json" &&
        *body->text==expected && !callback;
    if(!authArguments) return;
    retainedMap=*headers; InterlockedIncrement(&retainedMap->ref);
    QtFixtureValue request{std::make_shared<std::string>(unknownAuthTarget ? "https://as.hypergryph.com/unregistered-auth" : "https://as.hypergryph.com/user/auth/v1/token_by_phone_password")};
    Ark50QtCreateRequest(nullptr,4,&request,body);
    if(qtConsumed) { Ark50HgBasicResult(nullptr,0,nullptr); Ark50HgGrantResult(nullptr,0,&grantInfo); Ark50HgLoginStep(nullptr,4,2); }
}
extern "C" __declspec(dllexport) __declspec(noinline)
void Ark50WidgetShow(void*) { ++sdkEventSource[3]; }
extern "C" __declspec(dllexport) __declspec(noinline)
void Ark50SdkLogin() { InterlockedExchange(&loginRequested,1); }

extern "C" __declspec(dllexport) __declspec(noinline) void Ark50LoginContinuation() { ++sdkEventSource[1]; }
extern "C" __declspec(dllexport) __declspec(noinline) void Ark50NextFrameDispatch() { ++sdkEventSource[2]; }
extern "C" __declspec(dllexport) __declspec(noinline) void Ark50ManagedInitSuccess() { ++sdkEventSource[3]; }
extern "C" __declspec(dllexport) __declspec(noinline) void Ark50LoginWithPlugin() { ++sdkEventSource[0]; }
extern "C" __declspec(dllexport) __declspec(noinline) void Ark50WinLogin() { ++sdkEventSource[1]; }
extern "C" __declspec(dllexport) __declspec(noinline) bool Ark50IsNativePlugin() { return InterlockedCompareExchange(&loginRequested,0,0)==-1; }
static int managedBase,managedWin,managedOther,managedThreadTag,managedPromiseTag,managedGame,managedDialogClass,managedMetaClass,managedOwnerClass;
struct ManagedObject { void* klass; };
static ManagedObject managedSdk{&managedWin},managedForeign{&managedOther},managedPromise{&managedPromiseTag},managedDialog{&managedDialogClass},managedHgOwner{&managedOwnerClass};
struct ManagedMethod { unsigned token; bool isStatic; };
static ManagedMethod managedGetter{100663601,true},managedLogin{100663627,false},managedBusiness{100664745,false},managedMetaMethod{100663658,false},managedAccountMethod{100664714,true};
static int managedPreloginClass=0; static ManagedObject managedPrelogin{&managedPreloginClass};
static ManagedMethod managedTransition{100811028,false};static LONG preloginTransitions=0;
static int managedLoginResponseClass=0,managedSyncResponseClass=0;
static int managedLoginViewClass=0; static ManagedObject managedLoginView{&managedLoginViewClass};
static ManagedMethod managedPublicAuth{100663629,false};static LONG sdkAuthInvocations=0;
static ManagedMethod managedGameMain{100810491,false};static LONG gameMainInvocations=0;
static void* RecentSyntheticAccount();
struct SdkMetaFixture;
static bool IsSyntheticManagedPhone(void* value);
extern "C" __declspec(dllexport) SdkMetaFixture* Ark50LoadSdkMetadata();
static LONG managedBusinessInvocations=0,managedReadyFlag=1;
extern "C" __declspec(dllexport) __declspec(noinline) void Ark50NativePluginLogin() { ++sdkEventSource[1]; }
extern "C" __declspec(dllexport) __declspec(noinline) bool Ark50NativePluginReady(void* owner) { return owner==&managedHgOwner && InterlockedCompareExchange(&managedReadyFlag,0,0)==1; }
extern "C" __declspec(dllexport) __declspec(noinline) void Ark50LoginRender(void*) { ++sdkEventSource[2]; }
static DWORD managedMainThread=0; static LONG managedInvokeCount=0; static bool managedPluginQueued=false;
static bool managedWrongObject=false,managedWrongToken=false;
extern "C" __declspec(dllexport) __declspec(noinline) void* Ark50Managed_domain() { return &managedBase; }
extern "C" __declspec(dllexport) __declspec(noinline) void* Ark50Managed_assembly(void*,const char* name) { return std::strcmp(name,"Hypergryph.OneChannel.dll")==0 ? &managedBase : std::strcmp(name,"Assembly-CSharp.dll")==0 ? &managedGame : nullptr; }
extern "C" __declspec(dllexport) __declspec(noinline) void* Ark50Managed_image(void* p) { return p; }
extern "C" __declspec(dllexport) __declspec(noinline) void* Ark50Managed_klass(void*,const char* ns,const char* name) {
    if(std::strcmp(ns,"Torappu.UI.HotUpdate")==0 && std::strcmp(name,"HotUpdateViewController")==0) return &managedPreloginClass;
    if(std::strcmp(ns,"Torappu.UI.Login")==0 && std::strcmp(name,"LoginViewController")==0) return &managedLoginViewClass;
    if(std::strcmp(ns,"Torappu")==0 && std::strcmp(name,"LoginResponse")==0) return &managedLoginResponseClass;
    if(std::strcmp(ns,"Torappu")==0 && std::strcmp(name,"SyncDataResponse")==0) return &managedSyncResponseClass;
    if(std::strcmp(ns,"U8.SDK")==0 && std::strcmp(name,"SDKMeta")==0) return &managedMetaClass;
    if(std::strcmp(ns,"HGSDK.V2")==0 && std::strcmp(name,"HGSDKV2")==0) return &managedOwnerClass;
    if(std::strcmp(ns,"HGSDK.V2")==0 && std::strcmp(name,"HGSDKV2LoginDialog")==0) return &managedDialogClass;
    if(std::strcmp(ns,"U8.SDK")) return nullptr;
    return std::strcmp(name,"U8SDKInterface")==0 ? &managedBase : std::strcmp(name,"SDKInterfaceWIN")==0 ? &managedWin : nullptr;
}
extern "C" __declspec(dllexport) __declspec(noinline) ManagedMethod* Ark50Managed_method(void*,const char* name,int count) {
    if(count==0 && std::strcmp(name,"OnPanelFinishClick")==0) return &managedTransition;
    if(count==1 && std::strcmp(name,"PublicAuth")==0) return &managedPublicAuth;
    if(count==1 && std::strcmp(name,"StartMainLoginProcess")==0) return &managedGameMain;
    if(count==0 && std::strcmp(name,"GetRecentLoginUserFromSDK")==0) return &managedAccountMethod;
    if(count==0 && std::strcmp(name,"PublicLoadSDKMeta")==0) return &managedMetaMethod;
    if(count==2 && std::strcmp(name,"_LoginImpl")==0) return &managedBusiness;
    if(count) return nullptr; return std::strcmp(name,"get_Instance")==0 ? &managedGetter : std::strcmp(name,"PublicLogin")==0 ? &managedLogin : nullptr;
}
extern "C" __declspec(dllexport) __declspec(noinline) unsigned Ark50Managed_token(ManagedMethod* m) { return m->token+(managedWrongToken ? 1 : 0); }
extern "C" __declspec(dllexport) __declspec(noinline) unsigned Ark50Managed_flags(ManagedMethod* m,unsigned* impl) { *impl=0; return m->isStatic ? 2198 : 134; }
extern "C" __declspec(dllexport) __declspec(noinline) unsigned Ark50Managed_count(ManagedMethod* m) { return m==&managedBusiness ? 2 : (m==&managedGameMain || m==&managedPublicAuth) ? 1 : 0; }
extern "C" __declspec(dllexport) __declspec(noinline) void* Ark50Managed_object_class(ManagedObject* p) { return p->klass; }
extern "C" __declspec(dllexport) __declspec(noinline) bool Ark50Managed_assignable(void* b,void* c) { return b==&managedBase && c==&managedWin; }
extern "C" __declspec(dllexport) __declspec(noinline) void* Ark50Managed_thread() { return GetCurrentThreadId()==managedMainThread ? &managedThreadTag : nullptr; }
extern "C" __declspec(dllexport) __declspec(noinline) void* Ark50PublicLogin(void* object) {
    if(object!=&managedSdk) return nullptr; InterlockedIncrement(&managedInvokeCount); managedPluginQueued=true; return &managedPromise;
}
extern "C" __declspec(dllexport) __declspec(noinline) void* Ark50Managed_invoke(ManagedMethod* method,void* object,void* args,void** exception) {
    *exception=nullptr;
    if(method==&managedBusiness && object==&managedDialog && args && static_cast<void**>(args)[0] && *static_cast<int*>(static_cast<void**>(args)[0])==1 && IsSyntheticManagedPhone(static_cast<void**>(args)[1])) {
        InterlockedIncrement(&managedBusinessInvocations); Ark50SdkLogin(); return nullptr;
    }
    if(method==&managedTransition && object==&managedPrelogin && !args) { InterlockedIncrement(&preloginTransitions);return nullptr; }
    if(method==&managedPublicAuth && object==&managedSdk && args) { InterlockedIncrement(&sdkAuthInvocations);return &managedPromise; }
    if(method==&managedGameMain && object==&managedLoginView && args && !static_cast<void**>(args)[0]) { InterlockedIncrement(&gameMainInvocations); return nullptr; }
    if(args) { *exception=&managedForeign; return nullptr; }
    if(method==&managedGetter && !object) return managedWrongObject ? &managedForeign : &managedSdk;
    if(method==&managedAccountMethod && !object) return RecentSyntheticAccount();
    if(method==&managedMetaMethod && object==&managedSdk) return Ark50LoadSdkMetadata();
    if(method==&managedLogin) return Ark50PublicLogin(object); *exception=&managedForeign; return nullptr;
}
extern "C" __declspec(dllexport) __declspec(noinline) void Ark50ManagedFrame() { ++sdkEventSource[0]; }
extern "C" __declspec(dllexport) __declspec(noinline) void Ark50TickFrame() { sdkEventSource[0]+=2; }

struct ReturnString { void* klass; void* monitor; int32_t length; wchar_t chars[1]; };
extern "C" __declspec(dllexport) ReturnString* Ark50StringNew(const wchar_t*,int32_t);
static void* RecentSyntheticAccount() { return Ark50StringNew(L"00000000000",11); }
static bool IsSyntheticManagedPhone(void* value) {
    auto* text=static_cast<ReturnString*>(value);
    return text && text->length==11 && std::wmemcmp(text->chars,L"00000000000",11)==0;
}
struct SdkMetaFixture { void* klass=&managedMetaClass;void* monitor=nullptr;ReturnString* appID=nullptr;ReturnString* appKey=nullptr;ReturnString* channel=nullptr;ReturnString* token=nullptr;ReturnString* worldID=nullptr;ReturnString* extension=nullptr; };
static SdkMetaFixture sdkMeta;
extern "C" __declspec(dllexport) __declspec(noinline) SdkMetaFixture* Ark50LoadSdkMetadata() { sdkEventSource[0]+=3; return &sdkMeta; }
static ReturnString* configValue;
static ReturnString* versionValue;
static volatile uint32_t sdkInitialized = 0;
static volatile uint32_t markers = 0;
static uint32_t pinCount = 0;
extern "C" __declspec(dllexport) __declspec(noinline)
ReturnString* Ark50StringNew(const wchar_t* value, int32_t length) {
    if (length < 0 || length > 65536) return nullptr;
    auto* result = static_cast<ReturnString*>(HeapAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY,
        offsetof(ReturnString, chars) + (size_t(length) + 1) * sizeof(wchar_t)));
    if (!result) return nullptr;
    result->length = length;
    std::memcpy(result->chars, value, size_t(length) * sizeof(wchar_t));
    return result;
}
extern "C" __declspec(dllexport) __declspec(noinline)
int32_t Ark50StringLength(ReturnString* value) { return value->length; }
extern "C" __declspec(dllexport) __declspec(noinline)
const wchar_t* Ark50StringChars(ReturnString* value) { return value->chars; }
extern "C" __declspec(dllexport) __declspec(noinline)
uint32_t Ark50RetainString(ReturnString*, bool) { return ++pinCount; }
extern "C" __declspec(dllexport) __declspec(noinline)
void Ark50ReleaseString(uint32_t) { --pinCount; }
extern "C" __declspec(dllexport) __declspec(noinline)
uint32_t Ark50InitializationState() { return sdkInitialized; }
extern "C" __declspec(dllexport) __declspec(noinline)
void Ark50PreInit() { markers += 2; }
extern "C" __declspec(dllexport) __declspec(noinline)
void Ark50InitLibrary() { sdkInitialized++; Ark50PreInit(); }
extern "C" __declspec(dllexport) __declspec(noinline)
void Ark50InitSystems() { markers += 3; }
extern "C" __declspec(dllexport) __declspec(noinline)
void Ark50ConfirmConfig() { markers += 5; }
extern "C" __declspec(dllexport) __declspec(noinline)
void Ark50LoadSdk(int32_t index) { markers += index; }
extern "C" __declspec(dllexport) __declspec(noinline)
void Ark50DataCallback(int32_t index) { markers += index; }
extern "C" __declspec(dllexport) __declspec(noinline)
ReturnString* Ark50LoadExtraConfig() { markers += 7; return configValue; }
extern "C" __declspec(dllexport) __declspec(noinline)
ReturnString* Ark50BuildVersionUrl() { markers += 11; return versionValue; }

extern "C" __declspec(dllexport) __declspec(noinline)
int32_t Ark50GameUpdateInit() { markers += 17; return 0; }

extern "C" __declspec(dllexport) __declspec(noinline)
void Ark50OverrideRouter(void*, ReturnString* value) { markers += value->length; }

extern "C" __declspec(dllexport) __declspec(noinline)
bool Ark50SetNetworkResponse(void*, ReturnString* data) { markers += data->length; return data->length > 0; }

extern "C" __declspec(dllexport) __declspec(noinline)
void Ark50HgAppConfig(void*, int error, void*) { markers += error+1; }
extern "C" __declspec(dllexport) __declspec(noinline) void Ark50HgServerTime(void*, int error, void*) { markers += error+2; }
extern "C" __declspec(dllexport) __declspec(noinline) void Ark50HgInitReady(void*, bool success) { markers += success ? 4 : 0; }
extern "C" __declspec(dllexport) __declspec(noinline) void Ark50LoginResult(void*,ReturnString* text) { markers+=text->length; }
extern "C" __declspec(dllexport) __declspec(noinline) void Ark50LoginFailure(void*,void*) { markers+=9; }
extern "C" __declspec(dllexport) __declspec(noinline) void Ark50AsyncCallback(int index,ReturnString* value) { markers+=index+value->length; }
extern "C" __declspec(dllexport) __declspec(noinline) void Ark50SdkMessage(ReturnString* tag, ReturnString* value) { markers += tag->length + value->length; }

struct LatestInfo {
    void* klass; void* monitor; int32_t code; int32_t pad;
    ReturnString* version; int32_t action; int32_t updateType;
    ReturnString* updateInfo; int32_t state;
};
extern "C" __declspec(dllexport) __declspec(noinline)
void Ark50LatestGameCallback(void*, ReturnString* data) { markers += data->length; }
extern "C" __declspec(dllexport) __declspec(noinline)
bool Ark50CheckGameInfoAction(LatestInfo* data) { return data->code == 0 && data->action == 0; }

#ifdef ARK50_RETURN_FIXTURE_EMBEDDED
int Ark50SdkReturnFixtureMain(int argc, wchar_t** argv) {
#else

extern "C" __declspec(dllexport) __declspec(noinline) void Ark50ReadyToLoginWork() { ++markers; }
extern "C" __declspec(dllexport) __declspec(noinline) void Ark50PublicAuth() { ++markers; }
extern "C" __declspec(dllexport) __declspec(noinline) void Ark50GameSdkCompleted(){ ++markers; }
extern "C" __declspec(dllexport) __declspec(noinline) void Ark50LoginViewStart(void*) { ++markers; }
extern "C" __declspec(dllexport) __declspec(noinline) void Ark50StartMainLogin(void*,void*) { ++markers; }
extern "C" __declspec(dllexport) __declspec(noinline) void Ark50InvokeU8Auth(void*,ReturnString*) { ++markers; }
struct U8PostRequest { ReturnString* url; ReturnString* body; ReturnString* contentType; void* headers; };
static bool gameConsumed=false;
extern "C" __declspec(dllexport) __declspec(noinline) void Ark50U8Post(void*,U8PostRequest* request,void*) {
    HttpReceipt receipt{}; if(request->url && request->url->length>0) gameConsumed=Ark50OwnedGet(request->url->chars,request->url->length,&receipt)!=0;
}


extern "C" __declspec(dllexport) __declspec(noinline) void Ark50PreloginStart(void*) { ++markers; }
static ReturnString* authUrlValue=nullptr;static bool rejectU8Result=false;
extern "C" __declspec(dllexport) __declspec(noinline) ReturnString* Ark50AuthUrl() { ++markers;return authUrlValue; }
struct U8AuthResponseFixture { int32_t result=0,pad=0;ReturnString* uid=nullptr;ReturnString* channelUid=nullptr;ReturnString* token=nullptr; };
extern "C" __declspec(dllexport) __declspec(noinline) void Ark50AuthResult(void*,U8AuthResponseFixture*) { ++markers; }
extern "C" __declspec(dllexport) __declspec(noinline) void Ark50AuthCompleted(void*,void*) { ++markers; }
extern "C" __declspec(dllexport) __declspec(noinline) void Ark50U8AuthResponse(U8AuthResponseFixture* result,ReturnString*) {
    result->result=rejectU8Result ? 1 : 0;result->uid=Ark50StringNew(L"12345678",8);result->channelUid=Ark50StringNew(L"12345678",8);
    result->token=Ark50StringNew(L"0123456789abcdef0123456789abcdef",32);
}


struct LoginResponseFixture {void* klass=&managedLoginResponseClass;void* monitor=nullptr;int32_t result=0,pad=0;ReturnString* uid=nullptr;ReturnString* secret=nullptr;int32_t license=0,pad2=0;ReturnString* major=nullptr;};
struct SyncResponseFixture {void* klass=&managedSyncResponseClass;void* monitor=nullptr;void* user=nullptr;void* delta=nullptr;int32_t result=0,pad=0;int64_t ts=1;};
extern "C" __declspec(dllexport) __declspec(noinline) void Ark50LoginResponse(void*,LoginResponseFixture* response){ markers+=response->result; }
extern "C" __declspec(dllexport) __declspec(noinline) void Ark50SyncResponse(void*,SyncResponseFixture* response){ markers+=response->result; }
extern "C" __declspec(dllexport) __declspec(noinline) void Ark50PlayerReady(void*,bool){ ++markers; }
extern "C" __declspec(dllexport) __declspec(noinline) void Ark50HomeRequested(void*){ ++markers; }

int wmain(int argc, wchar_t** argv) {
#endif
    if (argc != 5 || !is_nonce(argv[2])) return 2;
    const std::wstring nonce(argv[2]), scenario(argv[4]);
    const bool clientWorkflow=scenario==L"synthetic_client_workflow";
    managedMainThread=GetCurrentThreadId();rejectU8Result=scenario==L"synthetic_u8_rejected";
    managedWrongObject=scenario==L"synthetic_wrong_object"; managedWrongToken=scenario==L"synthetic_wrong_method";
    if (scenario == L"late_ready") Ark50InitLibrary();
    const HMODULE gadget = LoadLibraryW(argv[1]);
    if (!gadget) { std::printf("{\"load_error\":%lu}\n", GetLastError()); return 3; }
    FILETIME create{}, exit{}, kernel{}, user{};
    if (!GetProcessTimes(GetCurrentProcess(), &create, &exit, &kernel, &user)) return 4;
    const uint64_t birth = (uint64_t(create.dwHighDateTime) << 32) | create.dwLowDateTime;
    LARGE_INTEGER frequency{};
    if (!QueryPerformanceFrequency(&frequency)) return 4;
    std::printf("{\"pid\":%lu,\"birth_filetime\":%llu,\"qpc_frequency\":%llu}\n",
        GetCurrentProcessId(), static_cast<unsigned long long>(birth),
        static_cast<unsigned long long>(frequency.QuadPart));
    std::fflush(stdout);
    if (std::getchar() != 'R') return 5;

    const std::wstring original = scenario == L"windows_query" ?
        L"https://launcher.hypergryph.com/api/game/get_latest?appcode=fixture&channel=default&version=80.0.0&platform=Windows&sub_channel=1&source=game" : scenario == L"wrong_target" ? L"https://unregistered.invalid/version" :
        L"https://ark50.fixture.invalid/version?appcode=80&source=synthetic";
    versionValue = Ark50StringNew(original.data(), int32_t(original.size()));
    std::wstring json = L"{\"gameConfig\":{\"channel\":\"synthetic\",\"env\":\"prod\"},\"nonce\":\"" + nonce + L"\"}";
    if (scenario == L"network_fields_privacy") json =
        L"{\"networkOptions\":{\"routerUrl\":\"https://router.fixture.invalid/start?token=private-route\","
        L"\"gameServerUrl\":\"https://user:pass@game.fixture.invalid/account?signature=secret\","
        L"\"sdkServerUrl\":\"https://sdk.fixture.invalid/{platform}/\","
        L"\"u8ServerUrl\":\"https://u8.fixture.invalid/{0}/token?nonce=sdk-secret\","
        L"\"paymentUrl\":\"https://payment.invalid/private-value\"},\"account\":{\"token\":\"not-collected\"}}";
    if (scenario.rfind(L"synthetic_",0)==0 || scenario == L"router_override" || scenario == L"router_hash_mismatch") json = L"{\"networkOptions\":{\"routerUrl\":\"\"},\"gameConfig\":{\"channel\":\"synthetic\",\"env\":\"prod\"}}";
    if (scenario == L"empty_configuration") json = L"";
    if (scenario == L"invalid_json") json = L"{";
    if (scenario == L"empty_object") json = L"{}";
    const std::wstring filename = L"sdk-" + nonce + L".bin";
    HANDLE seed = CreateFileW(filename.c_str(), GENERIC_WRITE, 0, nullptr, CREATE_NEW, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (seed == INVALID_HANDLE_VALUE) return 6;
    DWORD written = 0;
    const DWORD size = DWORD(json.size() * sizeof(wchar_t));
    const bool wrote = WriteFile(seed, json.data(), size, &written, nullptr) && written == size;
    CloseHandle(seed);
    if (!wrote) return 6;
    std::array<char, 2048> read{};
    const auto start = ticks();
    HANDLE handle = Ark50OwnedOpen(filename.c_str(), uint32_t(filename.size()), 0);
    if (handle == INVALID_HANDLE_VALUE) return 7;
    const int32_t count = Ark50OwnedRead(handle, 0, read.data(), uint32_t(read.size()));
    const BOOL closed = Ark50OwnedClose(handle, 0);
    const auto elapsed = ticks() - start;
    if (!closed || count != int32_t(size)) return 7;
    configValue = Ark50StringNew(reinterpret_cast<const wchar_t*>(read.data()), count / 2);
    if (scenario == L"malformed_length") configValue->length = INT_MAX;
    if (scenario == L"callback_burst") {
        for (int32_t index=0; index<10000; ++index) Ark50DataCallback(index);
        for (int32_t index=0; index<10000; ++index) if(Ark50IsNativePlugin()) return 20;
    }
    Ark50InitLibrary();
    if (Ark50GameUpdateInit() != 0) return 11;
    Ark50InitSystems();
    Ark50LoadSdk(42);
    ReturnString* received = Ark50LoadExtraConfig();
    const int32_t configChars = received ? received->length : -1;
    if (scenario == L"router_override" && (!received || std::wstring(received->chars,received->length).find(L"\"routerUrl\":\"http://127.0.0.1:") == std::wstring::npos)) return 12;
    if (scenario == L"router_override") {
        const std::wstring receivedJson(received->chars,received->length);
        const auto begin=receivedJson.find(L"http://127.0.0.1:");
        const auto end=receivedJson.find(L'"',begin);
        const auto route=receivedJson.substr(begin,end-begin);
        Ark50OverrideRouter(nullptr,Ark50StringNew(route.data(),int32_t(route.size())));
    }
    Ark50ConfirmConfig();
    ReturnString* target = Ark50BuildVersionUrl();
    HttpReceipt http{};
    BOOL consumed = FALSE;
    if (target && target->length > 0 && target->length <= 65536)
        consumed = Ark50OwnedGet(target->chars, uint32_t(target->length), &http);
    if (scenario == L"qt_positive" || scenario == L"qt_unknown" || scenario == L"qt_oversized" || scenario == L"qt_app_query" || scenario == L"qt_basic_query" || scenario == L"qt_agreement_query") {
        const std::string originalSdk=(scenario==L"qt_agreement_query" ? "https://as.hypergryph.com/u8/user/info/v2/agreement_version?token=0123456789abcdef0123456789abcdef" : scenario==L"qt_basic_query" ? "https://as.hypergryph.com/user/info/v1/basic?token=0123456789abcdef0123456789abcdef" : scenario==L"qt_app_query" ? "https://as.hypergryph.com/app/v1/config?appCode=0123456789abcdef&platform=3" : "https://sdk.fixture.invalid/app/v1/config?nonce=sdk-private") + (scenario==L"qt_oversized" ? std::string(8193,'x') : std::string());
        QtFixtureValue request{std::make_shared<std::string>(originalSdk)};
        Ark50QtCreateRequest(nullptr,2,&request,nullptr);
        if (*request.text != originalSdk) return 14;
        consumed=qtConsumed; http=qtHttp;
        if (consumed) { Ark50HgAppConfig(nullptr,0,nullptr); Ark50HgServerTime(nullptr,0,nullptr); Ark50HgInitReady(nullptr,true); }
        if (consumed) Ark50SdkMessage(Ark50StringNew(L"OnInitSuccess",13),Ark50StringNew(L"{\"code\":0}",10));
    }
    if (scenario.rfind(L"synthetic_",0)==0 && consumed) {
        unknownAuthTarget=scenario==L"synthetic_unknown";
        Ark50EventGet(sdkEventSource);
        Ark50HgAppConfig(nullptr,0,nullptr); Ark50HgServerTime(nullptr,0,nullptr); Ark50HgInitReady(nullptr,true);
        if(!clientWorkflow && (scenario!=L"synthetic_sdk_auth" && scenario!=L"synthetic_u8_rejected")) Ark50LoginViewStart(&managedLoginView);
        else { Ark50PreloginStart(&managedPrelogin);Ark50ReadyToLoginWork(); }
        const std::wstring localTarget(target->chars,target->length),origin=localTarget.substr(0,localTarget.find(L'/',7));
        const std::wstring network=L"{\"gs\":\""+origin+L"\",\"as\":\""+origin+L"\",\"u8\":\""+origin+L"/u8\"}";
        Ark50SetNetworkResponse(nullptr,Ark50StringNew(network.data(),int(network.size())));
        Ark50ManagedFrame();
        if(managedInvokeCount!=0) return 19; // Dispatcher leave is not the Unity tick boundary.
        Ark50TickFrame();
        if(clientWorkflow) { if(preloginTransitions!=1 || managedInvokeCount!=0) return 25;Ark50LoginViewStart(&managedLoginView);Ark50PublicLogin(&managedSdk); }
        if(managedPluginQueued) { Ark50LoginContinuation(); Ark50LoginWithPlugin(); Ark50NativePluginLogin();
            if(Ark50NativePluginReady(&managedHgOwner)) Ark50LoginRender(scenario==L"synthetic_wrong_dialog" ? &managedForeign : &managedDialog); }
        const ULONGLONG loginDeadline=GetTickCount64()+2000;
        while(!InterlockedCompareExchange(&loginRequested,0,0) && GetTickCount64()<loginDeadline) Sleep(1);
        if(loginRequested) Ark50WidgetShow(sdkEventSource);
        if(scenario==L"synthetic_destroyed") Ark50ObjectDestroy(sdkEventSource);
        if(scenario==L"synthetic_expired") Sleep(2200);
        if(queuedSdkWork) {
            auto task=std::move(queuedSdkWork);
            if(scenario==L"synthetic_thread") { std::thread worker(std::move(task)); worker.join(); } else task();
        }
        if(retainedMap) {
            if(retainedMap->ref!=1 || retainedMap->values["Content-Type"]!="application/json") return 17;
            if(InterlockedDecrement(&retainedMap->ref)==0) Ark50MapDestroy(retainedMap);
        }
        if(invalidMapFree || mapAllocations!=0) return 18;
        consumed=authArguments && qtConsumed; http=qtHttp;
    }
    if (consumed) {
        if(scenario.rfind(L"synthetic_",0)==0) {
            sdkMeta.token=Ark50StringNew(L"fixture-private-auth-token",26);
            sdkMeta.extension=Ark50StringNew(LR"({"status":0})",12);
            Ark50LoadSdkMetadata(); Ark50TickFrame();
            std::wstring sdkResult=LR"({"isSuc":true,"type":1,"code":"0123456789abcdef0123456789abcdef","uid":"12345678","token":"fixture-private-auth-token"})";
            if(scenario==L"synthetic_bad_result") sdkResult.replace(sdkResult.find(L"true"),4,L"false");
            Ark50LoginResult(nullptr,Ark50StringNew(sdkResult.data(),int(sdkResult.size())));
            if(clientWorkflow) Ark50GameSdkCompleted();
            Ark50TickFrame();
            if((scenario==L"synthetic_sdk_auth" || scenario==L"synthetic_u8_rejected")) {
                authUrlValue=Ark50StringNew(L"https://u8.fixture.invalid/user/v1/getToken",43);
                ReturnString* authUrl=Ark50AuthUrl();HttpReceipt receipt{};
                if(!Ark50OwnedGet(authUrl->chars,authUrl->length,&receipt)) return 23;
                U8AuthResponseFixture response{};
                const std::wstring authBody=LR"({"result":0,"uid":"12345678","channelUid":"12345678","token":"0123456789abcdef0123456789abcdef"})";
                Ark50U8AuthResponse(&response,Ark50StringNew(authBody.data(),int(authBody.size())));
                Ark50AuthResult(nullptr,&response);if(!rejectU8Result) Ark50AuthCompleted(nullptr,nullptr);
                Ark50TickFrame();if(preloginTransitions!=(rejectU8Result ? 0 : 1)) return 24;
                if(!rejectU8Result) { Ark50LoginViewStart(&managedLoginView);Ark50TickFrame(); }
            }
            if(gameMainInvocations!=((scenario==L"synthetic_bad_result" || rejectU8Result) ? 0 : 1) || sdkAuthInvocations!=((scenario==L"synthetic_sdk_auth" || scenario==L"synthetic_u8_rejected") ? 1 : 0)) return 21;
            const std::wstring u8Target=L"https://u8.fixture.invalid/user/v1/getToken";
            U8PostRequest request{Ark50StringNew(u8Target.data(),int(u8Target.size())),Ark50StringNew(LR"({"token":"fixture-secret"})",26),Ark50StringNew(L"application/json",16),nullptr};
            if(scenario!=L"synthetic_bad_result" && !rejectU8Result) Ark50U8Post(nullptr,&request,nullptr);
            if(gameConsumed!=(scenario!=L"synthetic_bad_result" && scenario!=L"synthetic_u8_unknown" && !rejectU8Result)) return 22;
            if(clientWorkflow && gameConsumed) {
                U8AuthResponseFixture response{};const std::wstring authBody=LR"({"result":0})";
                Ark50U8AuthResponse(&response,Ark50StringNew(authBody.data(),int(authBody.size())));Ark50AuthResult(nullptr,&response);Ark50AuthCompleted(nullptr,nullptr);
            }
            if((clientWorkflow || scenario==L"synthetic_sdk_auth" || scenario==L"synthetic_u8_rejected") && !rejectU8Result) {
                LoginResponseFixture login{};login.uid=Ark50StringNew(L"12345678",8);login.secret=Ark50StringNew(L"0123456789abcdef0123456789abcdef",32);
                Ark50LoginResponse(nullptr,&login);SyncResponseFixture sync{};Ark50SyncResponse(nullptr,&sync);Ark50PlayerReady(nullptr,false);Ark50HomeRequested(nullptr);
                // A rejected subsequent login must not retain the prior sync acceptance.
                if(clientWorkflow) { login.result=1;Ark50LoginResponse(nullptr,&login);Ark50PlayerReady(nullptr,false);Ark50HomeRequested(nullptr); }
            }
        }
        const std::wstring reply=L"{\"code\":0,\"action\":0,\"state\":0,\"version\":\"80.0.0\"}";
        Ark50LatestGameCallback(nullptr,Ark50StringNew(reply.data(),int32_t(reply.size())));
        LatestInfo info{}; info.version=Ark50StringNew(L"80.0.0",6);
        if (!Ark50CheckGameInfoAction(&info)) return 10;
        Ark50AsyncCallback(73,Ark50StringNew(LR"({"status":0})",12));
        if (scenario == L"router_override") {
            const std::wstring network=L"{\"funcVer\":\"V080\",\"gs\":\"http://127.0.0.1:18080/?token=network-secret\",\"as\":\"http://127.0.0.1:18080/\"}";
            if (!Ark50SetNetworkResponse(nullptr,Ark50StringNew(network.data(),int32_t(network.size())))) return 13;
        }
    }
    std::printf("{\"nonce\":\"%ls\",\"file_ticks\":%llu,\"read_bytes\":%ld,\"handle\":\"0x%llx\","
        "\"business_invocations\":%ld,\"managed_invocations\":%ld,\"auth_arguments\":%s,\"sdk_target_chars\":%llu,\"config_chars\":%ld,\"consumed\":%s,\"http\":{\"status\":%lu,\"bytes\":%lu}}\n", nonce.c_str(),
        static_cast<unsigned long long>(elapsed), long(count),
        static_cast<unsigned long long>(reinterpret_cast<uintptr_t>(handle)), long(managedBusinessInvocations), long(managedInvokeCount), authArguments ? "true" : "false", static_cast<unsigned long long>(qtTargetChars), long(configChars),
        consumed ? "true" : "false", http.status, http.bytes);
    std::fflush(stdout);
    return std::getchar() == 'Q' ? 0 : 9;
}
