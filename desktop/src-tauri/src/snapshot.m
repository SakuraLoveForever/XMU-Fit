#import <WebKit/WebKit.h>

// Capture only this app's WebKit content, without desktop recording permission.
void fitness_snapshot(void *view, const char *path) {
    WKWebView *webView = (__bridge WKWebView *)view;
    NSString *file = [NSString stringWithUTF8String:path];
    WKSnapshotConfiguration *config = [WKSnapshotConfiguration new];
    config.snapshotWidth = @1080;
    [webView takeSnapshotWithConfiguration:config completionHandler:^(NSImage *image, NSError *error) {
        if (!image) {
            NSLog(@"WebKit snapshot failed: %@", error);
            return;
        }
        NSBitmapImageRep *bitmap = [NSBitmapImageRep imageRepWithData:image.TIFFRepresentation];
        NSData *png = [bitmap representationUsingType:NSBitmapImageFileTypePNG properties:@{}];
        if (![png writeToFile:file atomically:YES]) {
            NSLog(@"Could not save WebKit snapshot");
        }
    }];
}
