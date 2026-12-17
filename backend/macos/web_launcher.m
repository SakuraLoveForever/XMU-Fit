#import <AppKit/AppKit.h>

// A short-lived Finder entry. The desktop controller owns the lock and HTTP server.
int main(void) {
    @autoreleasepool {
        [NSApplication sharedApplication];
        NSURL *folder = NSBundle.mainBundle.bundleURL.URLByDeletingLastPathComponent;
        NSURL *main = [folder URLByAppendingPathComponent:@"XMU Fit.app" isDirectory:YES];
        NSBundle *bundle = [NSBundle bundleWithURL:main];
        NSDictionary *env = NSProcessInfo.processInfo.environment;
        BOOL testing = env[@"FITNESS_WEB_TEST_DIR"] != nil;
        if ([bundle.bundleIdentifier isEqualToString:@"cn.xmufit.desktop"] &&
            [bundle.infoDictionary[@"CFBundleVersion"] isEqual:NSBundle.mainBundle.infoDictionary[@"CFBundleVersion"]]) {
            NSWorkspaceOpenConfiguration *config = [NSWorkspaceOpenConfiguration configuration];
            // Always deliver a web activation, even when the desktop is already open.
            config.createsNewApplicationInstance = YES;
            config.activates = NO;
            NSMutableDictionary *child = [@{@"FITNESS_OPEN_BROWSER": @"1"} mutableCopy];
            if (testing) {
                child[@"FITNESS_WEB_TEST_DIR"] = env[@"FITNESS_WEB_TEST_DIR"];
                child[@"FITNESS_OFFLINE_STORAGE"] = @"1";
            }
            config.environment = child;
            __block BOOL done = NO, ok = NO;
            [NSWorkspace.sharedWorkspace openApplicationAtURL:main configuration:config
                completionHandler:^(NSRunningApplication *app, NSError *error) {
                    ok = app != nil && !error;
                    done = YES;
                }];
            NSDate *limit = [NSDate dateWithTimeIntervalSinceNow:30];
            while (!done && limit.timeIntervalSinceNow > 0)
                [NSRunLoop.currentRunLoop runUntilDate:[NSDate dateWithTimeIntervalSinceNow:0.05]];
            if (ok) return 0;
        }
        if (!testing) {
            NSAlert *alert = [NSAlert new];
            alert.messageText = @"无法打开 XMU Fit 网页版";
            alert.informativeText = @"请将同一安装包中的 XMU Fit 和 XMU Fit 网页版一起拖入“应用程序”，先打开一次主程序，再试一次。";
            [alert runModal];
        }
        return 1;
    }
}
