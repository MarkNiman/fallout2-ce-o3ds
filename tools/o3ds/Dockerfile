# Default official devkitPro image; override with an inspected digest for exact rebuilds.
ARG BASE_IMAGE=devkitpro/devkitarm:latest
FROM ${BASE_IMAGE}
# devkitPro image includes 3ds-dev and 3ds-portlibs; record installed versions.
# Build host-side packagers from fixed revisions for the image's own glibc.
RUN set -eux; \
    git init /tmp/project-ctr; \
    git -C /tmp/project-ctr fetch --depth=1 https://github.com/3DSGuy/Project_CTR.git e8f5f529c54ff9b22a2491a480ffa69206bf7b19; \
    git -C /tmp/project-ctr checkout --detach FETCH_HEAD; \
    make -C /tmp/project-ctr/makerom deps; \
    make -C /tmp/project-ctr/makerom -j2; \
    install -m 755 /tmp/project-ctr/makerom/bin/makerom /opt/devkitpro/tools/bin/makerom; \
    mkdir -p /opt/o3ds-tool-notices; \
    cp /tmp/project-ctr/makerom/LICENSE /opt/o3ds-tool-notices/makerom-LICENSE; \
    rm -rf /tmp/project-ctr
RUN set -eux; \
    git init /tmp/bannertool; \
    git -C /tmp/bannertool fetch --depth=1 https://github.com/carstene1ns/3ds-bannertool.git da573b13418acd0ac1803b43b30e8a155e5f83e2; \
    git -C /tmp/bannertool checkout --detach FETCH_HEAD; \
    cmake -S /tmp/bannertool -B /tmp/bannertool/build -DCMAKE_BUILD_TYPE=Release; \
    cmake --build /tmp/bannertool/build -j2; \
    install -m 755 /tmp/bannertool/build/bannertool /opt/devkitpro/tools/bin/bannertool; \
    cp /tmp/bannertool/LICENSE.txt /opt/o3ds-tool-notices/bannertool-LICENSE.txt; \
    rm -rf /tmp/bannertool
ENV PATH=/opt/devkitpro/devkitARM/bin:/opt/devkitpro/tools/bin:$PATH
