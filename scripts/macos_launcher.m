#define PY_SSIZE_T_CLEAN
#include <Python.h>
#import <Cocoa/Cocoa.h>
#import <UserNotifications/UserNotifications.h>
#include <string.h>

typedef void (*NotificationCallback)(const char *identifier);

@interface ThetaNotifications : NSObject <UNUserNotificationCenterDelegate>
@property (nonatomic, readonly) NSMutableSet<NSString *> *requests;
@property (nonatomic) NotificationCallback callback;
- (void)openNotification:(NSString *)identifier;
@end

static ThetaNotifications *notifications;

static NSString *activationName(void) {
    return [NSBundle.mainBundle.bundleIdentifier stringByAppendingString:@".notification-opened"];
}

@implementation ThetaNotifications

- (instancetype)init {
    self = [super init];
    if (self) {
        _requests = [NSMutableSet new];
        [NSDistributedNotificationCenter.defaultCenter addObserver:self
                                                          selector:@selector(peerOpenedNotification:)
                                                              name:activationName()
                                                            object:nil];
    }
    return self;
}

- (void)openNotification:(NSString *)identifier {
    if ([self.requests containsObject:identifier]) {
        [self.requests removeObject:identifier];
        if (self.callback) {
            if (@available(macOS 14.0, *)) {
                [NSApp activate];
            } else {
                [NSApp activateIgnoringOtherApps:YES];
            }
            self.callback(identifier.UTF8String);
        }
    }
}

- (void)peerOpenedNotification:(NSNotification *)event {
    dispatch_async(dispatch_get_main_queue(), ^{
        [self openNotification:event.object];
    });
}

- (void)userNotificationCenter:(UNUserNotificationCenter *)center
       willPresentNotification:(UNNotification *)notification
         withCompletionHandler:(void (^)(UNNotificationPresentationOptions))completion {
    if (@available(macOS 11.0, *)) {
        completion(UNNotificationPresentationOptionBanner | UNNotificationPresentationOptionList);
    } else {
        completion(UNNotificationPresentationOptionAlert);
    }
}

- (void)userNotificationCenter:(UNUserNotificationCenter *)center
  didReceiveNotificationResponse:(UNNotificationResponse *)response
           withCompletionHandler:(void (^)(void))completion {
    if ([response.actionIdentifier isEqualToString:UNNotificationDefaultActionIdentifier]) {
        NSString *identifier = response.notification.request.identifier;
        dispatch_async(dispatch_get_main_queue(), ^{
            if ([self.requests containsObject:identifier]) {
                [self openNotification:identifier];
            } else {
                // macOS may deliver the click to another window of the same bundle.
                [NSDistributedNotificationCenter.defaultCenter postNotificationName:activationName()
                                                                             object:identifier
                                                                           userInfo:nil
                                                                 deliverImmediately:YES];
            }
        });
    }
    completion();
}

@end

__attribute__((visibility("default")))
void theta_notifications_set_callback(NotificationCallback callback) {
    notifications.callback = callback;
}

__attribute__((visibility("default")))
void theta_notifications_send(const char *key, const char *title, const char *body) {
    @autoreleasepool {
        NSString *identifier = [NSString stringWithUTF8String:key];
        UNMutableNotificationContent *content = [UNMutableNotificationContent new];
        content.title = [NSString stringWithUTF8String:title];
        content.body = [NSString stringWithUTF8String:body];
        UNNotificationRequest *request = [UNNotificationRequest requestWithIdentifier:identifier
                                                                              content:content trigger:nil];
        [notifications.requests addObject:identifier];
        UNUserNotificationCenter *center = UNUserNotificationCenter.currentNotificationCenter;
        [center requestAuthorizationWithOptions:UNAuthorizationOptionAlert
                              completionHandler:^(BOOL granted, NSError *error) {
            dispatch_async(dispatch_get_main_queue(), ^{
                if (![notifications.requests containsObject:identifier]) {
                    return;
                }
                if (granted) {
                    [center addNotificationRequest:request withCompletionHandler:^(NSError *sendError) {
                        if (sendError) {
                            NSLog(@"ThetaIDE notification failed: %@", sendError.localizedDescription);
                            dispatch_async(dispatch_get_main_queue(), ^{
                                [notifications.requests removeObject:identifier];
                            });
                        }
                    }];
                } else {
                    [notifications.requests removeObject:identifier];
                    if (error) {
                        NSLog(@"ThetaIDE notification permission request failed: %@", error.localizedDescription);
                    }
                }
            });
        }];
    }
}

__attribute__((visibility("default")))
void theta_notifications_clear(void) {
    NSArray *identifiers = notifications.requests.allObjects;
    UNUserNotificationCenter *center = UNUserNotificationCenter.currentNotificationCenter;
    [center removePendingNotificationRequestsWithIdentifiers:identifiers];
    [center removeDeliveredNotificationsWithIdentifiers:identifiers];
    [notifications.requests removeAllObjects];
    notifications.callback = NULL;
}

int main(int argc, char *argv[]) {
    @autoreleasepool {
        NSBundle *bundle = NSBundle.mainBundle;
        NSString *checkout = bundle.bundlePath.stringByDeletingLastPathComponent.stringByDeletingLastPathComponent;
        NSString *python = [checkout stringByAppendingPathComponent:@"venv/bin/python"];
        NSString *entrypoint = [checkout stringByAppendingPathComponent:@"frontend/__main__.py"];
        setenv("THETAIDE_APP_BUNDLE", bundle.executablePath.fileSystemRepresentation, 1);

        // Keep AppKit and Python in the bundle's process so macOS can deliver clicks to it.
        notifications = [ThetaNotifications new];
        UNUserNotificationCenter.currentNotificationCenter.delegate = notifications;

        char *arguments[argc + 2];
        arguments[0] = (char *)python.fileSystemRepresentation;
        arguments[1] = (char *)entrypoint.fileSystemRepresentation;
        int count = 2;
        for (int i = 1; i < argc; i++) {
            if (i != 1 || strncmp(argv[i], "-psn_", 5) != 0) {
                arguments[count++] = argv[i];
            }
        }
        arguments[count] = NULL;

        PyConfig config;
        PyConfig_InitPythonConfig(&config);
        PyStatus status = PyConfig_SetBytesString(&config, &config.executable, arguments[0]);
        if (!PyStatus_Exception(status)) {
            status = PyConfig_SetBytesArgv(&config, count, arguments);
        }
        if (!PyStatus_Exception(status)) {
            status = Py_InitializeFromConfig(&config);
        }
        PyConfig_Clear(&config);
        if (PyStatus_Exception(status)) {
            Py_ExitStatusException(status);
        }
        return Py_RunMain();
    }
}
