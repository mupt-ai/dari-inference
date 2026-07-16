import { describe, expect, it } from "vitest";
import {
  officialSwebenchDockerImageForInstanceId,
  resolveOfficialSwebenchDockerImage,
  summarizeSwebenchSetupMetadata,
} from "./swebench_setup.js";

describe("official SWE-bench Docker image setup resolver", () => {
  it("derives Docker Hub instance images from SWE-bench instance IDs", () => {
    expect(officialSwebenchDockerImageForInstanceId("astropy__astropy-7166")).toBe(
      "swebench/sweb.eval.x86_64.astropy_1776_astropy-7166:latest",
    );

    const resolved = resolveOfficialSwebenchDockerImage(
      {
        instance_id: "django__django-16877",
        repo: "django/django",
        version: "4.2",
      },
      "/testbed",
    );

    expect(resolved).toMatchObject({
      mode: "official_swebench_image",
      repo: "django/django",
      version: "4.2",
      instanceId: "django__django-16877",
      dockerImage: "swebench/sweb.eval.x86_64.django_1776_django-16877:latest",
      workdir: "/testbed",
      setupCommands: [],
    });
    expect(resolved.metadata).toMatchObject({
      bridge: "official_swebench_docker_image",
      setupCommandCount: 0,
      installCommand: null,
    });
  });

  it("rejects malformed instance IDs", () => {
    expect(() => officialSwebenchDockerImageForInstanceId("astropy-7166")).toThrow(
      "Cannot derive official SWE-bench Docker image from invalid instance_id astropy-7166",
    );
  });

  it("summarizes image setup metadata without setup-package fields", () => {
    const resolved = resolveOfficialSwebenchDockerImage(
      {
        instance_id: "astropy__astropy-7166",
        repo: "astropy/astropy",
        version: "1.3",
      },
      "/testbed",
    );

    expect(summarizeSwebenchSetupMetadata(resolved.metadata)).toMatchObject({
      mode: "official_swebench_image",
      repo: "astropy/astropy",
      version: "1.3",
      dockerImage: "swebench/sweb.eval.x86_64.astropy_1776_astropy-7166:latest",
      workdir: "/testbed",
      setupCommandCount: 0,
    });
  });
});
