/* omx_il_min.h - minimal OpenMAX IL 1.1.2 type/struct subset needed by g3_sink.c.
 *
 * These are the standardised Khronos OpenMAX IL ABI types (not vendor-specific), trimmed
 * to the handful the sink uses: state/command/port-definition/video-format params, the
 * buffer header, the component vtable, and the IL call macros. Layout follows the IL
 * 1.1.2 spec so it binds to the device's libOmxCore.so at runtime via dlsym of the C
 * entrypoints (OMX_Init / OMX_GetHandle / OMX_FreeHandle / OMX_SetupTunnel / OMX_Deinit).
 *
 * NDK dropped the OMX headers, hence this local subset. If the device's IL build differs
 * in struct size, confirm against its headers/liblog at install time (see README §Finalize).
 */
#ifndef OMX_IL_MIN_H
#define OMX_IL_MIN_H
#include <stdint.h>

typedef uint8_t  OMX_U8;  typedef int8_t  OMX_S8;
typedef uint16_t OMX_U16; typedef int16_t OMX_S16;
typedef uint32_t OMX_U32; typedef int32_t OMX_S32;
typedef void*    OMX_PTR; typedef void*   OMX_HANDLETYPE; typedef char* OMX_STRING;
typedef enum OMX_BOOL { OMX_FALSE = 0, OMX_TRUE = 1 } OMX_BOOL;

typedef union OMX_VERSIONTYPE {
	struct { OMX_U8 nVersionMajor, nVersionMinor, nRevision, nStep; } s;
	OMX_U32 nVersion;
} OMX_VERSIONTYPE;

typedef enum OMX_ERRORTYPE { OMX_ErrorNone = 0 } OMX_ERRORTYPE;

typedef enum OMX_STATETYPE {
	OMX_StateInvalid, OMX_StateLoaded, OMX_StateIdle, OMX_StateExecuting,
	OMX_StatePause, OMX_StateWaitForResources
} OMX_STATETYPE;

typedef enum OMX_COMMANDTYPE {
	OMX_CommandStateSet, OMX_CommandFlush, OMX_CommandPortDisable,
	OMX_CommandPortEnable, OMX_CommandMarkBuffer
} OMX_COMMANDTYPE;

typedef enum OMX_DIRTYPE { OMX_DirInput, OMX_DirOutput } OMX_DIRTYPE;

typedef enum OMX_INDEXTYPE {
	OMX_IndexParamPortDefinition   = 0x02000003,
	OMX_IndexParamVideoInit        = 0x02000004,
	OMX_IndexParamVideoPortFormat  = 0x07000001
} OMX_INDEXTYPE;

typedef enum OMX_VIDEO_CODINGTYPE {
	OMX_VIDEO_CodingUnused = 0, OMX_VIDEO_CodingAutoDetect, OMX_VIDEO_CodingMPEG2,
	OMX_VIDEO_CodingH263, OMX_VIDEO_CodingMPEG4, OMX_VIDEO_CodingWMV,
	OMX_VIDEO_CodingRV, OMX_VIDEO_CodingAVC
} OMX_VIDEO_CODINGTYPE;

typedef enum OMX_COLOR_FORMATTYPE {
	OMX_COLOR_FormatUnused = 0,
	OMX_COLOR_FormatYUV420Planar = 0x13,
	OMX_COLOR_FormatYUV420SemiPlanar = 0x15
} OMX_COLOR_FORMATTYPE;

typedef enum OMX_BUFFERSUPPLIERTYPE {
	OMX_BufferSupplyUnspecified, OMX_BufferSupplyInput, OMX_BufferSupplyOutput
} OMX_BUFFERSUPPLIERTYPE;

#define OMX_VERSION_SET(v) do { (v).s.nVersionMajor=1;(v).s.nVersionMinor=1;(v).s.nRevision=2;(v).s.nStep=0; } while(0)

typedef struct OMX_VIDEO_PORTDEFINITIONTYPE {
	OMX_STRING cMIMEType; OMX_PTR pNativeRender;
	OMX_U32 nFrameWidth, nFrameHeight; OMX_S32 nStride; OMX_U32 nSliceHeight;
	OMX_U32 nBitrate, xFramerate; OMX_BOOL bFlagErrorConcealment;
	OMX_VIDEO_CODINGTYPE eCompressionFormat; OMX_COLOR_FORMATTYPE eColorFormat;
	OMX_PTR pNativeWindow;
} OMX_VIDEO_PORTDEFINITIONTYPE;

typedef struct OMX_AUDIO_PORTDEFINITIONTYPE { OMX_STRING cMIMEType; OMX_PTR pNativeRender; OMX_BOOL bFlagErrorConcealment; OMX_U32 eEncoding; } OMX_AUDIO_PORTDEFINITIONTYPE;
typedef struct OMX_IMAGE_PORTDEFINITIONTYPE { OMX_STRING cMIMEType; OMX_PTR pNativeRender; OMX_U32 nFrameWidth, nFrameHeight; OMX_S32 nStride; OMX_U32 nSliceHeight; OMX_BOOL bFlagErrorConcealment; OMX_U32 eCompressionFormat, eColorFormat; OMX_PTR pNativeWindow; } OMX_IMAGE_PORTDEFINITIONTYPE;
typedef struct OMX_OTHER_PORTDEFINITIONTYPE { OMX_U32 eFormat; } OMX_OTHER_PORTDEFINITIONTYPE;

typedef enum OMX_PORTDOMAINTYPE { OMX_PortDomainAudio, OMX_PortDomainVideo, OMX_PortDomainImage, OMX_PortDomainOther } OMX_PORTDOMAINTYPE;

typedef struct OMX_PARAM_PORTDEFINITIONTYPE {
	OMX_U32 nSize; OMX_VERSIONTYPE nVersion; OMX_U32 nPortIndex;
	OMX_DIRTYPE eDir; OMX_U32 nBufferCountActual, nBufferCountMin, nBufferSize;
	OMX_BOOL bEnabled, bPopulated; OMX_PORTDOMAINTYPE eDomain;
	union {
		OMX_AUDIO_PORTDEFINITIONTYPE audio;
		OMX_VIDEO_PORTDEFINITIONTYPE video;
		OMX_IMAGE_PORTDEFINITIONTYPE image;
		OMX_OTHER_PORTDEFINITIONTYPE other;
	} format;
	OMX_BOOL bBuffersContiguous; OMX_U32 nBufferAlignment;
} OMX_PARAM_PORTDEFINITIONTYPE;

typedef struct OMX_VIDEO_PARAM_PORTFORMATTYPE {
	OMX_U32 nSize; OMX_VERSIONTYPE nVersion; OMX_U32 nPortIndex, nIndex;
	OMX_VIDEO_CODINGTYPE eCompressionFormat; OMX_COLOR_FORMATTYPE eColorFormat; OMX_U32 xFramerate;
} OMX_VIDEO_PARAM_PORTFORMATTYPE;

typedef struct OMX_PARAM_PORTDEFINITIONTYPE OMX_PARAM_PORTDEFINITIONTYPE;

typedef struct OMX_BUFFERHEADERTYPE {
	OMX_U32 nSize; OMX_VERSIONTYPE nVersion;
	OMX_U8 *pBuffer; OMX_U32 nAllocLen, nFilledLen, nOffset;
	OMX_PTR pAppPrivate, pPlatformPrivate, pInputPortPrivate, pOutputPortPrivate;
	OMX_HANDLETYPE hMarkTargetComponent; OMX_PTR pMarkData;
	OMX_U32 nTickCount; int64_t nTimeStamp; OMX_U32 nFlags, nOutputPortIndex, nInputPortIndex;
} OMX_BUFFERHEADERTYPE;

#define OMX_BUFFERFLAG_EOS      0x00000001
#define OMX_BUFFERFLAG_STARTTIME 0x00000002
#define OMX_BUFFERFLAG_CODECCONFIG 0x00000080
#define OMX_BUFFERFLAG_SYNCFRAME 0x00000040

typedef struct OMX_CALLBACKTYPE {
	OMX_ERRORTYPE (*EventHandler)(OMX_HANDLETYPE, OMX_PTR, OMX_U32, OMX_U32, OMX_U32, OMX_PTR);
	OMX_ERRORTYPE (*EmptyBufferDone)(OMX_HANDLETYPE, OMX_PTR, OMX_BUFFERHEADERTYPE*);
	OMX_ERRORTYPE (*FillBufferDone)(OMX_HANDLETYPE, OMX_PTR, OMX_BUFFERHEADERTYPE*);
} OMX_CALLBACKTYPE;

typedef struct OMX_COMPONENTTYPE {
	OMX_U32 nSize; OMX_VERSIONTYPE nVersion; OMX_PTR pComponentPrivate; OMX_PTR pApplicationPrivate;
	OMX_ERRORTYPE (*GetComponentVersion)(OMX_HANDLETYPE,OMX_STRING,OMX_VERSIONTYPE*,OMX_VERSIONTYPE*,void*);
	OMX_ERRORTYPE (*SendCommand)(OMX_HANDLETYPE, OMX_COMMANDTYPE, OMX_U32, OMX_PTR);
	OMX_ERRORTYPE (*GetParameter)(OMX_HANDLETYPE, OMX_INDEXTYPE, OMX_PTR);
	OMX_ERRORTYPE (*SetParameter)(OMX_HANDLETYPE, OMX_INDEXTYPE, OMX_PTR);
	OMX_ERRORTYPE (*GetConfig)(OMX_HANDLETYPE, OMX_INDEXTYPE, OMX_PTR);
	OMX_ERRORTYPE (*SetConfig)(OMX_HANDLETYPE, OMX_INDEXTYPE, OMX_PTR);
	OMX_ERRORTYPE (*GetExtensionIndex)(OMX_HANDLETYPE, OMX_STRING, OMX_INDEXTYPE*);
	OMX_ERRORTYPE (*GetState)(OMX_HANDLETYPE, OMX_STATETYPE*);
	OMX_ERRORTYPE (*ComponentTunnelRequest)(OMX_HANDLETYPE,OMX_U32,OMX_HANDLETYPE,OMX_U32,OMX_PTR);
	OMX_ERRORTYPE (*UseBuffer)(OMX_HANDLETYPE,OMX_BUFFERHEADERTYPE**,OMX_U32,OMX_PTR,OMX_U32,OMX_U8*);
	OMX_ERRORTYPE (*AllocateBuffer)(OMX_HANDLETYPE,OMX_BUFFERHEADERTYPE**,OMX_U32,OMX_PTR,OMX_U32);
	OMX_ERRORTYPE (*FreeBuffer)(OMX_HANDLETYPE, OMX_U32, OMX_BUFFERHEADERTYPE*);
	OMX_ERRORTYPE (*EmptyThisBuffer)(OMX_HANDLETYPE, OMX_BUFFERHEADERTYPE*);
	OMX_ERRORTYPE (*FillThisBuffer)(OMX_HANDLETYPE, OMX_BUFFERHEADERTYPE*);
	OMX_ERRORTYPE (*SetCallbacks)(OMX_HANDLETYPE, OMX_CALLBACKTYPE*, OMX_PTR);
	OMX_ERRORTYPE (*ComponentDeInit)(OMX_HANDLETYPE);
	OMX_ERRORTYPE (*UseEGLImage)(OMX_HANDLETYPE,OMX_BUFFERHEADERTYPE**,OMX_U32,OMX_PTR,void*);
	OMX_ERRORTYPE (*ComponentRoleEnum)(OMX_HANDLETYPE,OMX_U8*,OMX_U32);
} OMX_COMPONENTTYPE;

#define OMX_C(h) ((OMX_COMPONENTTYPE*)(h))
#define OMX_SendCommand(h,c,p,d)   OMX_C(h)->SendCommand((h),(c),(p),(d))
#define OMX_GetParameter(h,i,p)    OMX_C(h)->GetParameter((h),(i),(p))
#define OMX_SetParameter(h,i,p)    OMX_C(h)->SetParameter((h),(i),(p))
#define OMX_GetConfig(h,i,p)       OMX_C(h)->GetConfig((h),(i),(p))
#define OMX_SetConfig(h,i,p)       OMX_C(h)->SetConfig((h),(i),(p))
#define OMX_GetState(h,s)          OMX_C(h)->GetState((h),(s))
#define OMX_AllocateBuffer(h,b,p,a,s) OMX_C(h)->AllocateBuffer((h),(b),(p),(a),(s))
#define OMX_FreeBuffer(h,p,b)      OMX_C(h)->FreeBuffer((h),(p),(b))
#define OMX_EmptyThisBuffer(h,b)   OMX_C(h)->EmptyThisBuffer((h),(b))
#define OMX_FillThisBuffer(h,b)    OMX_C(h)->FillThisBuffer((h),(b))
#define OMX_SetCallbacks(h,c,d)    OMX_C(h)->SetCallbacks((h),(c),(d))

#define OMX_INIT_STRUCT(s) do { memset(&(s),0,sizeof(s)); (s).nSize=sizeof(s); OMX_VERSION_SET((s).nVersion); } while(0)

#endif /* OMX_IL_MIN_H */
